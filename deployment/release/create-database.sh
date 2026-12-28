#!/usr/bin/env bash
# Creates AssetForge's database and login on a SQL Server that runs in Docker. Safe to run again. It touches no other database.
#   bash create-database.sh create-database.sql [container]          (the .sql written by setup-host.sh)
set -Eeuo pipefail
FILE="${1:?usage: create-database.sh create-database.sql [container]}" CONTAINER="${2:-sqlserver}"
[[ -s "$FILE" ]] || { echo "$FILE is missing." >&2; exit 1; }
# The administrator password never leaves the container.
query() { docker exec -i "$CONTAINER" sh -c 'tool=$(ls /opt/mssql-tools*/bin/sqlcmd | tail -n 1); SQLCMDPASSWORD="${MSSQL_SA_PASSWORD:-$SA_PASSWORD}" exec "$tool" -S localhost -U sa -C -I -b -l 5 -h -1 -W "$@"' sh "$@"; }
query < "$FILE" >/dev/null
query -Q "SET NOCOUNT ON; SELECT CONCAT('Database ready: ', name, ', ', collation_name, ', row versions ', CASE is_read_committed_snapshot_on WHEN 1 THEN 'on' ELSE 'OFF' END) FROM sys.databases WHERE name = N'AssetForge';"
