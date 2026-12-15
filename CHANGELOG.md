# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- All AI now goes through the LiteLLM gateway (`ASSETFORGE_LLM_GATEWAY_URL` / `ASSETFORGE_LLM_GATEWAY_KEY`, aliases `assetforge-vision` and `assetforge`).
  Without it the AI features are off and the text planner uses its rules.
- Cloud AI panel: keys are LiteLLM gateway keys (gateway URL + key); per-key limits default to 0 (the gateway enforces its own). A 429 or a
  spent LiteLLM budget cools the key and fails over to the next one.

### Removed
- Direct Gemini and Grok providers (and the `google-genai` dependency), free-only mode and "allow paid usage". Old Gemini/Grok keys stay in the
  database but are listed as "removed provider" and never used; queued agent jobs with a `provider` parameter still load.
- Local vision services in the API (`ASSETFORGE_VLM_URL`, `ASSETFORGE_VLM_TOKEN`), the `vlm` compose service, `docker-compose.gpu.yml` and
  `tasks.sh up` / `gpu_box.sh up`. The Qwen2.5-VL benchmark tooling remains for offline measurements.
- The Ollama text planner (`ASSETFORGE_LLM_URL`, `ASSETFORGE_LLM_MODEL`) and `ASSETFORGE_LLM_GATEWAY_ONLY`.
- `scripts/ai/gemini_compare.py` was renamed to `scripts/ai/ai_compare.py` and uses the gateway.

### Added
- Initial documentation scaffolding.

### Changed
- _Nothing yet._

### Deprecated
- _Nothing yet._

### Removed
- _Nothing yet._

### Fixed
- _Nothing yet._

### Security
- _Nothing yet._

## [0.1.0] - 2026-11-26

### Added
- Project bootstrapped.

[Unreleased]: https://github.com/HowTo-Software/application.assetforge/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/HowTo-Software/application.assetforge/releases/tag/v0.1.0
