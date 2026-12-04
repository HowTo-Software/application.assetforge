"""Choosing the GPU machine (RTX 4090 and/or DGX Spark) that renders a 3D model: single jobs, recommendations and shipments."""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from test_shipments import archive_files, create, items_by_name, make_zip, upload, wait_status  # noqa: F401 (fixtures live in conftest)

SAMPLE = {"temperature_c": 45, "utilization_percent": 2, "ram_total_mb": 120000, "ram_available_mb": 110000, "vram_total_mb": 24564, "vram_free_mb": 24000}


def reference(client, admin) -> str:
    buf = BytesIO()
    Image.new("RGB", (96, 64), "orange").save(buf, "PNG")
    return client.post("/api/v1/references", headers=admin, files={"file": ("r.png", buf.getvalue())}).json()["id"]


def machines_pair(make_worker):
    spark = make_worker("Spark-GB10", kind="nvidia", features=("engine.trellis2-gguf", "engine.pixal3d-sv", "engine.reference-prep"))
    rtx = make_worker("Caixa-GPU", kind="nvidia", features=("engine.trellis2-gguf", "engine.pixal3d-sv", "engine.reference-prep"))
    spark.heartbeat(telemetry={"engine_gpu": {**SAMPLE, "unified": True, "name": "NVIDIA GB10"}})
    rtx.heartbeat(telemetry={"engine_gpu": {**SAMPLE, "unified": False, "name": "NVIDIA GeForce RTX 4090"}})
    return spark, rtx


def job(client, admin, ref, **over):
    body = {"name": "Peça", "job_type": "experimental.reconstruct", "formats": ["glb"],
            "params": {"engine": "trellis2-gguf", "category": "prop", "references": {"front": ref}}} | over
    r = client.post("/api/v1/jobs", headers=admin, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_workers_report_their_machine(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    by_id = {w["id"]: w["machine"] for w in client.get("/api/v1/workers", headers=admin).json()}
    assert by_id[spark.id] == "spark" and by_id[rtx.id] == "4090"


def test_job_runs_only_on_the_selected_machine(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    ref = reference(client, admin)
    only_rtx = job(client, admin, ref, machines=["4090"])
    assert only_rtx["requirements"]["machines"] == ["4090"]
    assert spark.lease() is None  # the Spark must not take a job reserved for the 4090
    assert rtx.lease()["job_id"] == only_rtx["id"]

    only_spark = job(client, admin, ref, name="Só Spark", machines=["spark"])
    assert rtx.lease() is None
    assert spark.lease()["job_id"] == only_spark["id"]


def test_both_machines_or_none_means_any_free_machine(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    ref = reference(client, admin)
    both = job(client, admin, ref, machines=["spark", "4090"])
    leases = [spark.lease(), rtx.lease()]
    assert sum(1 for x in leases if x) == 1 and next(x for x in leases if x)["job_id"] == both["id"]
    free = job(client, admin, ref, name="Qualquer")
    assert "machines" not in free["requirements"]
    leases = [spark.lease(), rtx.lease()]
    assert sum(1 for x in leases if x) == 1


def test_machine_conflicts_and_invalid_values_are_refused(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    ref = reference(client, admin)
    body = {"name": "x", "job_type": "experimental.reconstruct", "formats": ["glb"],
            "params": {"engine": "trellis2-gguf", "category": "prop", "references": {"front": ref}}}
    assert client.post("/api/v1/jobs", headers=admin, json=body | {"machines": ["4090"], "worker_id": spark.id}).status_code == 422
    assert client.post("/api/v1/jobs", headers=admin, json=body | {"machines": ["4090"], "worker_id": rtx.id}).status_code == 201
    assert client.post("/api/v1/jobs", headers=admin, json=body | {"machines": ["tpu"]}).status_code == 422
    assert client.get("/api/v1/engines/recommend?machines=tpu", headers=admin).status_code == 422


def test_recommendation_follows_the_selected_machine(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    for wanted, who in (("spark", spark), ("4090", rtx)):
        r = client.get(f"/api/v1/engines/recommend?mode=image&category=prop&resolution=1024&machines={wanted}", headers=admin).json()
        assert r["worker"]["id"] == who.id


def test_shipment_machine_choice_per_shipment_and_per_item(client, admin, make_worker):
    spark, rtx = machines_pair(make_worker)
    uid = upload(client, admin, make_zip({"a.png": archive_files()["props/crate.png"], "b.png": archive_files()["props/barrel.png"],
                                          "c.png": archive_files()["solo.png"]}))
    sid = create(client, admin, uid, machines=["spark"], engine="trellis2-gguf")
    shipment = wait_status(client, admin, sid, ("ready", "failed"))
    assert shipment["options"]["machines"] == ["spark"]
    engines = client.get("/api/v1/shipments/engines", headers=admin).json()
    assert engines["machines"] == {"4090": 1, "spark": 1}
    assert client.post(f"/api/v1/shipments/{sid}/items/assign", headers=admin, json={"where_category": "none", "set_machines": ["spark", "4090"]}).json()["changed"] == 3
    b = items_by_name(shipment)["b"]
    assert client.patch(f"/api/v1/shipments/{sid}/items/{b['id']}", headers=admin, json={"machines": ["4090"]}).json()["machines"] == ["4090"]
    c = items_by_name(shipment)["c"]
    assert client.patch(f"/api/v1/shipments/{sid}/items/{c['id']}", headers=admin, json={"machines": []}).json()["machines"] == []  # back to the shipment's choice

    out = client.post(f"/api/v1/shipments/{sid}/enqueue", headers=admin, json={}).json()
    assert out["jobs_created"] == 3, out
    jobs = client.get(f"/api/v1/jobs?batch_id={out['batch_id']}&limit=50", headers=admin).json()
    rows = jobs["items"] if isinstance(jobs, dict) else jobs
    got = {j["name"]: client.get(f"/api/v1/jobs/{j['id']}", headers=admin).json()["requirements"].get("machines") for j in rows}
    assert got == {"a": ["4090", "spark"], "b": ["4090"], "c": ["spark"]}
