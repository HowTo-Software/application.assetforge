# 10. Development

## Setup
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
cd apps/dashboard && npm ci && cd ../..
```
The Python packages are plain directories added to `PYTHONPATH` by `pyproject.toml` (`tool.pytest.ini_options.pythonpath`): `apps/api`,
`workers/cpu`, `generators/*`, `pipeline/*`, `packages/asset-contract` and `tests`. Outside pytest (scripts, the doc generator) export the
same list yourself.

## Tests
```bash
pytest                                   # backend: unit + integration (SQLite)
cd apps/dashboard && npm test            # Vitest
cd apps/dashboard && npm run build && npx playwright test   # browser, against a real API and worker (starts tests/e2e/stack.py)
cd apps/dashboard && npm run check:functions                # only the function check
```
The **function check** (`e2e/functions.spec.ts`) uses every function of the dashboard in a real browser and gives each one a named result. A function
also fails when anything behind the screen breaks: a page error, a console error or a refused request that the test does not list as expected. The AI is
a stand-in (`tests/support/fake_gateway.py`). A new function needs an entry there. CI runs the whole browser suite.

Set `ASSETFORGE_TEST_MSSQL_URL` (a disposable SQL Server and a login that may create databases) to run the suite against SQL Server; CI does. Tests that need Blender or real GPUs are skipped or use clearly marked
simulated servers; a feature must not be described as validated on the strength of a simulation.

## Conventions
* **The contract is the single source of truth** (`packages/asset-contract`). Change job parameters or manifest fields there first.
* Keep user-visible strings in Portuguese in the dashboard and add the English text to `apps/dashboard/src/english.ts`; `tests/i18n.test.ts` fails on any text without one.
* Tests accompany every behaviour change; a regression gets a test that fails without the fix.
* No silent fallbacks that fake success: refuse and say why (for example BLEND/FBX without Blender).
* Commits: `type(scope): summary` (for example `fix(engines): …`), body explains the *why*.

## Generated documentation
`docs/*/12-api-reference.md` and `13-configuration.md` are **generated**; do not edit them by hand.
```bash
PYTHONPATH="<paths from pyproject>" python scripts/docs/generate_reference.py          # rewrite
PYTHONPATH="<paths from pyproject>" python scripts/docs/generate_reference.py --check  # fail if out of date (used by a test)
```
The generator walks the FastAPI routers (method, path, access level, summary) and the settings class. To describe a new environment
variable, add its text (EN and PT-BR) to `DESCRIPTIONS` in the generator.

## Adding things
* **A new engine:** add it to `ENGINES` in the contract, implement the run in `workers/cpu/assetforge_worker/engine_job.py`, add a test and
  a Dockerfile/compose entry.
* **A new endpoint:** add it to a router with the right `require_*` dependency, a summary line, a test, then regenerate the reference.
* **A new dashboard page:** create it under `apps/dashboard/src/pages`, register it in `nav.ts` and `App.tsx`, translate the strings, add its functions to the function check.

## Repository layout
See [Architecture](02-architecture.md#components). Historical engineering notes remain in `docs/*.md` (not translated).
