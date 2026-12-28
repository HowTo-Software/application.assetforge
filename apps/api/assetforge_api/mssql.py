"""Microsoft SQL Server, the production database. Differences that would fail silently are corrected here, once, for every query:

* **Row locks.** SQLAlchemy drops ``with_for_update()`` on SQL Server without an error. The compiler turns it into
  ``UPDLOCK, ROWLOCK`` (plus ``READPAST`` for ``skip_locked``).
* **Text.** ``VARCHAR`` loses characters outside the server's code page: ``NVARCHAR`` is used for columns and parameters.
* **Booleans.** ``BIT`` has no ``IS 0`` / ``IS 1``.
* **One statement at a time** per connection: results are read in full before the next query.

A statement takes at most 2100 parameters: long id lists go through ``db.chunked``. The database itself needs a case-sensitive
collation and READ_COMMITTED_SNAPSHOT (``check_database``); ``scripts/db/create_assetforge_db.sql`` creates it that way.

``python -m assetforge_api.mssql backup`` writes a copy-only backup on the database server (used before every deploy).
"""

from __future__ import annotations

import sys

from sqlalchemy import JSON, String, Text, create_engine, text
from sqlalchemy.dialects.mssql.base import MSSQLCompiler
from sqlalchemy.dialects.mssql.pyodbc import MSDialect_pyodbc, _Unicode_pyodbc
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine import cursor as cursor_strategies
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql import util as sql_util
from sqlalchemy.sql.elements import False_, True_


@compiles(String, "mssql")
def _nvarchar(type_, compiler, **kw):  # noqa: ANN001
    return f"NVARCHAR({type_.length or 'max'})"


@compiles(Text, "mssql")
@compiles(JSON, "mssql")  # not the JSON type of SQL Server 2025: the same schema on every version
def _nvarchar_max(type_, compiler, **kw):  # noqa: ANN001
    return "NVARCHAR(max)"


class Compiler(MSSQLCompiler):
    def visit_select(self, select, *args, **kw):  # noqa: ANN001
        lock = select._for_update_arg
        if lock is not None:
            hint = "WITH (UPDLOCK, ROWLOCK, READPAST)" if lock.skip_locked else "WITH (UPDLOCK, ROWLOCK)"
            for table in {t for f in select.get_final_froms() for t in sql_util.find_tables(f, include_aliases=True)}:
                select = select.with_hint(table, hint, "mssql")
        return super().visit_select(select, *args, **kw)

    def visit_is__binary(self, binary, operator, **kw):  # noqa: ANN001
        if isinstance(binary.right, (False_, True_)):
            return f"{self.process(binary.left, **kw)} = {self.process(binary.right, **kw)}"
        return self._generate_generic_binary(binary, " IS ", **kw)

    def visit_is_not_binary(self, binary, operator, **kw):  # noqa: ANN001
        if isinstance(binary.right, (False_, True_)):
            left = self.process(binary.left, **kw)
            return f"({left} IS NULL OR {left} <> {self.process(binary.right, **kw)})"
        return self._generate_generic_binary(binary, " IS NOT ", **kw)


class ExecutionContext(MSDialect_pyodbc.execution_ctx_cls):
    """Reads results in full: a query inside a loop over another result would otherwise fail on the same connection."""

    def post_exec(self):
        super().post_exec()
        if self.cursor_fetch_strategy is cursor_strategies._DEFAULT_FETCH and self.cursor.description:
            self.cursor_fetch_strategy = cursor_strategies.FullyBufferedCursorFetchStrategy(
                self.cursor, self.cursor.description, self.cursor.fetchall())


def configure(engine: Engine) -> None:
    import pyodbc

    pyodbc.pooling = False  # SQLAlchemy already pools; the driver manager would keep closed connections open
    engine.dialect.statement_compiler = Compiler
    engine.dialect.execution_ctx_cls = ExecutionContext
    engine.dialect.colspecs = {**engine.dialect.colspecs, String: _Unicode_pyodbc}


def lock(db: Session, name: str, timeout_ms: int = 30_000) -> None:
    """Exclusive application lock, held until the end of the transaction."""
    result = db.execute(text("SET NOCOUNT ON; DECLARE @r int; EXEC @r = sp_getapplock @Resource = :name, @LockMode = 'Exclusive', "
                             "@LockOwner = 'Transaction', @LockTimeout = :timeout; SELECT @r"),
                        {"name": name, "timeout": timeout_ms}).scalar_one()
    if result < 0:
        raise TimeoutError(f"could not acquire the database lock {name} (sp_getapplock={result})")


def check_database(conn: Connection) -> None:
    snapshot, collation = conn.execute(text(
        "SELECT is_read_committed_snapshot_on, collation_name FROM sys.databases WHERE name = DB_NAME()")).one()
    problems = []
    if not snapshot:
        problems.append("READ_COMMITTED_SNAPSHOT is off (readers would block writers)")
    if "_CS_" not in collation and "_BIN" not in collation:
        problems.append(f"collation {collation} ignores case (names and ids can differ only by case)")
    if problems:
        raise RuntimeError("SQL Server database not usable: " + "; ".join(problems) + ". Create it with scripts/db/create_assetforge_db.sql.")


def backup(engine: Engine) -> str:
    """Copy-only backup in the server's own backup folder, replacing the previous one. Other backup chains are not disturbed."""
    database = engine.url.database
    name = f"{database}_predeploy.bak"
    raw = engine.raw_connection()
    try:
        raw.driver_connection.autocommit = True
        cursor = raw.cursor()
        cursor.execute(f"BACKUP DATABASE [{database.replace(']', ']]')}] TO DISK = ? WITH COPY_ONLY, INIT, CHECKSUM, COMPRESSION", name)
        while cursor.nextset():  # the backup is cancelled if its messages are not read to the end
            pass
    finally:
        raw.invalidate()
    return name


if __name__ == "__main__":
    from .config import get_settings

    if sys.argv[1:] != ["backup"]:
        sys.exit("usage: python -m assetforge_api.mssql backup")
    print(f"backup: {backup(create_engine(get_settings().database_url))}")
