"""Database rules the queue depends on. The ``mssql`` tests need real concurrent connections to a disposable SQL Server."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import sqlalchemy as sa
from assetforge_api.db import Database, utcnow
from assetforge_api.models import Asset, Job, Shipment, ShipmentItem, Worker
from assetforge_api.scheduler import try_lease
from conftest import MSSQL_SERVER, make_settings, mssql_url
from sqlalchemy.exc import DBAPIError, IntegrityError

needs_mssql = pytest.mark.skipif(not MSSQL_SERVER, reason="ASSETFORGE_TEST_MSSQL_URL is not set")


def _job(n: int, asset: str, **over) -> Job:
    return Job(id=f"job_{n:05d}", name=f"j{n}", asset_id=asset, job_type="procedural.building",
               requirements={"features": ["procedural.building"]}, **over)


def test_jobs_without_an_idempotency_key_do_not_collide_but_equal_keys_do(app):
    with app.state.db.session() as db:
        db.add_all([_job(1, "a"), _job(2, "b"), _job(3, "c", idempotency_key="k")])
        db.commit()
        db.add(_job(4, "d", idempotency_key="k"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_more_ids_than_one_statement_can_take(client, app, admin):
    ids = [f"job_{n:05d}" for n in range(2500)]
    with app.state.db.session() as db:
        db.add_all([_job(n, f"a{n}", status="failed") for n in range(2500)])
        db.commit()
    r = client.post("/api/v1/jobs/delete", headers=admin, json={"ids": ids})
    assert r.status_code == 200 and r.json() == {"deleted": 2500}, r.text


def test_text_keeps_every_character_and_analysis_is_searchable_with_accents(client, app, admin):
    with app.state.db.session() as db:
        db.add(Shipment(id="shp_1", name="Remessa 建物 🏠", upload_id=""))
        db.flush()
        db.add(ShipmentItem(id="itm_1", shipment_id="shp_1", name="x", analysis={"subject": "Portão de ferro 🏠"}))
        db.commit()
    r = client.get("/api/v1/shipments/shp_1", headers=admin, params={"q": "portão"}).json()
    assert r["name"] == "Remessa 建物 🏠" and r["items_total"] == 1


def test_times_come_back_exactly_as_stored(app):
    now = utcnow()
    with app.state.db.session() as db:
        db.add(_job(1, "a", created_at=now))
        db.commit()
    with app.state.db.session() as db:  # the lease scan pages by created_at: a rounded value would skip or repeat jobs
        assert db.scalar(sa.select(Job.created_at).where(Job.created_at == now)) == now


def test_postgresql_is_refused_with_a_clear_message():
    with pytest.raises(ValueError, match="mssql"):
        Database("postgresql://u:p@localhost/x")


@needs_mssql
@pytest.mark.mssql
def test_two_workers_never_get_the_same_job_or_the_same_asset(app, tmp_path, make_worker):
    settings = make_settings(tmp_path)
    threads, jobs = 8, 40
    ids = [make_worker(limits={"max_concurrent_jobs": 100, "cpu_cores": 1000, "ram_mb": 10_000_000}).id for _ in range(threads)]
    with app.state.db.session() as db:
        db.add_all([Asset(id=f"a{n}", name="x") for n in range(jobs // 2)])
        db.add_all([_job(n, f"a{n % (jobs // 2)}") for n in range(jobs)])  # two jobs per asset: only one of them may run
        db.commit()
    barrier = Barrier(threads)

    def drain(worker_id: str) -> list[tuple[str, str]]:
        got = []
        barrier.wait()
        for _ in range(jobs):
            with app.state.db.session() as db:
                job = try_lease(db, db.get(Worker, worker_id), settings)
                db.commit()
                if job is not None:
                    got.append((job.id, job.asset_id))
        return got

    with ThreadPoolExecutor(threads) as pool:
        leased = [pair for got in pool.map(drain, ids) for pair in got]
    assert len(leased) == jobs // 2
    assert len({j for j, _ in leased}) == len({a for _, a in leased}) == jobs // 2


@needs_mssql
@pytest.mark.mssql
def test_a_locked_row_blocks_other_lockers_and_skip_locked_moves_on(app):
    with app.state.db.session() as db:
        db.add_all([Asset(id="a1", name="x"), Asset(id="a2", name="y")])
        db.commit()
    query = sa.select(Asset.id).order_by(Asset.id)
    with app.state.db.session() as one, app.state.db.session() as two:
        assert one.scalar(query.where(Asset.id == "a1").with_for_update()) == "a1"
        assert two.scalars(query.with_for_update(skip_locked=True)).all() == ["a2"]
        assert two.scalars(query).all() == ["a1", "a2"]  # plain readers never wait
        two.execute(sa.text("SET LOCK_TIMEOUT 200"))
        with pytest.raises(DBAPIError, match="1222"):
            two.scalar(query.where(Asset.id == "a1").with_for_update())
        two.rollback()
        two.connection().invalidate()


@needs_mssql
@pytest.mark.mssql
def test_simultaneous_text_requests_share_one_reference_job(client, app, admin):
    body = {"name": "Casa", "job_type": "experimental.reconstruct", "formats": ["glb"],
            "params": {"engine": "trellis2-gguf", "prompt": "a small stone house", "seed": 7, "references": {}}}
    barrier = Barrier(6)

    def post(_):
        barrier.wait()
        return client.post("/api/v1/studio/text", headers=admin, json=body)

    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(post, range(6)))
    assert [r.status_code for r in answers] == [201] * 6, [r.text for r in answers]
    assert len({r.json()["params"]["reference_job_id"] for r in answers}) == 1


@needs_mssql
@pytest.mark.mssql
def test_a_database_with_the_wrong_settings_is_refused(app):
    engine = sa.create_engine(MSSQL_SERVER, isolation_level="AUTOCOMMIT")
    name = sa.make_url(mssql_url).database + "_bad"
    with engine.connect() as c:
        c.exec_driver_sql(f"CREATE DATABASE [{name}] COLLATE SQL_Latin1_General_CP1_CI_AS")
    bad = Database(sa.make_url(mssql_url).set(database=name).render_as_string(hide_password=False))
    try:
        with pytest.raises(RuntimeError, match="READ_COMMITTED_SNAPSHOT.*ignores case"):
            bad.create_all()
    finally:
        bad.dispose()
        with engine.connect() as c:
            c.exec_driver_sql(f"DROP DATABASE [{name}]")
        engine.dispose()
