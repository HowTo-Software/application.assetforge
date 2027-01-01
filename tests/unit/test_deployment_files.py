"""Static checks of the single-node Docker deployment (Docker itself is not available here: these catch regressions of the
design rules, they do not prove the containers build or run)."""

import re
from pathlib import Path

import yaml
from assetforge_api.folder_import import NAS_ROOT
from assetforge_intel_ai.presets import AIPG_COMMIT, COMFYUI_VERSION

ROOT = Path(__file__).resolve().parents[2]
DEP = ROOT / "deployment"
COMPOSE = yaml.safe_load((DEP / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
ENV_EXAMPLE = (DEP / "single-node.env.example").read_text(encoding="utf-8")
RELEASE = yaml.safe_load((DEP / "release" / "compose.yml").read_text(encoding="utf-8"))["services"]


def test_expected_services_and_profiles():
    assert set(SERVICES) == {"api", "worker-cpu", "comfyui", "worker-gpu", "ai-tools", "triposr", "sf3d", "worker-ai", "triposr-setup", "sf3d-setup", "cpu3d-tools"}
    assert SERVICES["comfyui"]["profiles"] == ["ai"] and SERVICES["worker-gpu"]["profiles"] == ["ai"] and SERVICES["ai-tools"]["profiles"] == ["tools"]
    assert "profiles" not in SERVICES["api"] and "profiles" not in SERVICES["worker-cpu"]  # work without AI


def test_only_the_api_publishes_a_port():
    for name, svc in SERVICES.items():
        assert bool(svc.get("ports")) == (name == "api"), name
    assert SERVICES["comfyui"]["expose"] == ["8188"]  # ComfyUI has no authentication: internal network only


def test_cpu3d_providers_are_cpu_only_internal_and_resource_limited():
    for name in ("triposr", "sf3d"):
        svc = SERVICES[name]
        assert svc["profiles"] == ["cpu3d"] and "devices" not in svc and "ports" not in svc and "expose" not in svc
        assert "cpu3d-models:/models" in svc["volumes"] and svc["cap_drop"] == ["ALL"]
        assert str(svc["cpus"]).startswith("${") and str(svc["mem_limit"]).startswith("${")
        assert "HF_TOKEN" not in svc["environment"]  # the gated-weights token never reaches the long-running services
    assert "HF_TOKEN" in SERVICES["sf3d-setup"]["environment"] and SERVICES["sf3d-setup"]["profiles"] == ["tools"]
    w = SERVICES["worker-ai"]["environment"]
    assert w["ASSETFORGE_CPU3D_PROVIDERS"] == "${ASSETFORGE_CPU3D_PROVIDERS:-sf3d=http://sf3d:8080,triposr=http://triposr:8080}" and "devices" not in SERVICES["worker-ai"]
    assert SERVICES["worker-gpu"]["environment"]["ASSETFORGE_ENABLE_INTEL_AI"] == "${ASSETFORGE_ENABLE_INTEL_AI:-0}"  # Intel stays opt-in


def test_gpu_via_dri_without_privileged_or_nvidia():
    text = (DEP / "docker-compose.yml").read_text(encoding="utf-8").lower()
    for name in ("comfyui", "worker-gpu", "ai-tools"):
        assert "/dev/dri:/dev/dri" in SERVICES[name]["devices"], name
    for name in ("triposr", "sf3d", "worker-ai", "worker-cpu"):
        assert "devices" not in SERVICES[name], name  # CPU services never touch /dev/dri
    for name, svc in SERVICES.items():
        assert not svc.get("privileged"), name
        assert svc.get("security_opt") == ["no-new-privileges:true"], name
        assert svc.get("cap_drop") == ["ALL"], name
        assert "runtime" not in svc and "gpus" not in svc and "deploy" not in svc, name
    assert not re.search(r"runtime:\s*nvidia|\bgpus:|capabilities:\s*\[gpu\]|image:.*(cuda|nvidia)", text)
    assert "nvidia" not in (DEP / "Dockerfile.comfyui").read_text(encoding="utf-8").lower().replace("sem cuda/nvidia", "")


def test_gpu_worker_is_single_job_and_models_are_readonly_for_services():
    assert SERVICES["worker-gpu"]["environment"]["ASSETFORGE_WORKER_MAX_JOBS"] == 1
    assert "ai-models:/models:ro" in SERVICES["worker-gpu"]["volumes"]
    assert "ai-models:/models" in SERVICES["ai-tools"]["volumes"]  # only the tools job may write models
    assert SERVICES["worker-gpu"]["environment"]["ASSETFORGE_AI_ALLOW_UNVALIDATED"] == "${ASSETFORGE_AI_ALLOW_UNVALIDATED:-0}"


def test_persistent_volumes_cover_models_assets_db_and_state():
    assert {"assets", "ai-models", "cpu3d-models", "worker-cpu-state", "worker-gpu-state", "worker-ai-state"} <= set(COMPOSE["volumes"])


def test_resource_limits_are_configurable():
    for name in ("api", "worker-cpu", "comfyui", "worker-gpu", "worker-ai", "triposr", "sf3d"):
        assert str(SERVICES[name]["cpus"]).startswith("${") and str(SERVICES[name]["mem_limit"]).startswith("${"), name


def test_env_example_defines_every_required_variable():
    defined = set(re.findall(r"^([A-Z0-9_]+)=", ENV_EXAMPLE, flags=re.M))
    required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", (DEP / "docker-compose.yml").read_text(encoding="utf-8")))
    assert required <= defined, required - defined
    assert "ASSETFORGE_DATABASE_URL=mssql+pyodbc://" in ENV_EXAMPLE and "HOST_DO_BANCO" in ENV_EXAMPLE  # placeholder, never a real address


def test_release_settings_written_by_setup_cover_what_compose_requires():
    required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", (DEP / "release" / "compose.yml").read_text(encoding="utf-8")))
    written = set(re.findall(r"^([A-Z0-9_]+)=", (DEP / "release" / "setup-host.sh").read_text(encoding="utf-8"), flags=re.M))
    assert required - {"ASSETFORGE_IMAGE_TAG"} <= written, required - written


def test_release_is_hardened_and_pins_the_database_certificate():
    assert set(RELEASE) == {"api", "worker-cpu"} and "ports" not in RELEASE["worker-cpu"]
    for name, svc in RELEASE.items():
        assert svc["cap_drop"] == ["ALL"] and svc["security_opt"] == ["no-new-privileges:true"], name
        assert "build" not in svc and "${ASSETFORGE_IMAGE_TAG" in svc["image"], name
    url = RELEASE["api"]["environment"]["ASSETFORGE_DATABASE_URL"]
    assert "Encrypt=strict" in url and "ServerCertificate=" in url and "TrustServerCertificate" not in url


def test_release_reads_nas_folders_and_cannot_write_to_them():
    api = RELEASE["api"]
    nas = next(v for v in api["volumes"] if isinstance(v, dict) and v["target"] == "/data/sources")
    assert nas["read_only"] is True and nas["bind"]["propagation"] == "rslave"  # a NAS mounted after the API started must show up
    assert "ASSETFORGE_IMPORT_SOURCES" in api["environment"]
    assert NAS_ROOT.as_posix() == nas["target"]  # the API only trusts a folder there while it is mounted
    script = (DEP / "release" / "add-nas-source.sh").read_text(encoding="utf-8")
    assert f"POINT={nas['source']}/$NAME" in script and f"$NAME={nas['target']}/$NAME" in script


def test_no_secrets_or_hardcoded_addresses_in_deployment_files():
    for f in [p for p in DEP.rglob("*") if p.is_file()] + [ROOT / "scripts" / "install_single_node.sh"]:
        t = f.read_text(encoding="utf-8")
        assert not re.search(r"192\.168\.\d+\.\d+", t), f.name


def test_pinned_versions_match_code():
    d = (DEP / "Dockerfile.comfyui").read_text(encoding="utf-8")
    assert f"AIPG_COMMIT={AIPG_COMMIT}" in d and f"COMFY_TAG={COMFYUI_VERSION}" in d
    assert AIPG_COMMIT in (ROOT / "scripts/intel_ai/install_node.sh").read_text(encoding="utf-8")


def test_dockerfile_copy_sources_exist():
    for df in ("Dockerfile.worker", "Dockerfile.central"):
        for m in re.finditer(r"^COPY\s+(?!--from)(\S+)\s", (DEP / df).read_text(encoding="utf-8"), flags=re.M):
            assert (ROOT / m.group(1)).exists(), (df, m.group(1))


def test_ai_goes_only_through_the_gateway():
    env = SERVICES["api"]["environment"]
    assert "ASSETFORGE_LLM_GATEWAY_URL" in env and "ASSETFORGE_LLM_GATEWAY_KEY" in env
    assert not any(k.startswith(("ASSETFORGE_VLM_", "ASSETFORGE_LLM_URL", "ASSETFORGE_LLM_MODEL")) or k == "ASSETFORGE_LLM_GATEWAY_ONLY" for k in env)
    assert "vlm" not in SERVICES and "vlm-models" not in COMPOSE["volumes"] and not (DEP / "docker-compose.gpu.yml").exists()


def test_dockerfiles_have_no_literal_backslash_n_continuations():
    for p in DEP.glob("Dockerfile.*"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            assert not (line.startswith(("ENV ", "RUN ")) and "\n" in line and not line.lstrip().startswith("#") and "printf" not in line and "echo" not in line), f"{p.name}:{i}"


def test_triposr_gpu_image_and_script_exist_with_cuda_and_a_token():
    d = (DEP / "Dockerfile.triposr-gpu").read_text(encoding="utf-8")
    assert "nvidia/cuda" in d and "devel" in d and "PROVIDER_DEVICE=cuda:0" in d and "torchmcubes" in d
    sh = (ROOT / "scripts" / "vlm" / "gpu_box.sh").read_text(encoding="utf-8")
    assert "PROVIDER_TOKEN" in sh and "--gpus all" in sh and "--cap-drop ALL" in sh


def test_nas_override_only_moves_the_api_assets_to_an_external_volume():
    nas = yaml.safe_load((DEP / "docker-compose.nas.yml").read_text(encoding="utf-8"))
    assert set(nas["services"]) == {"api"} and nas["services"]["api"] == {"volumes": ["nas-assets:/data/storage"]}
    assert SERVICES["api"]["volumes"] == ["assets:/data/storage"]  # same target: the override replaces it
    assert nas["volumes"]["nas-assets"]["external"] is True and "driver_opts" not in nas["volumes"]["nas-assets"]  # no credentials here
