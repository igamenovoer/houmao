# Proposal

## Why

Installing `houmao-cccc` currently requires building or installing a second unpublished distribution from `packages/houmao-cccc/` into the same Python environment as `houmao` and passing `--with-executables-from` under `uv tool install`. Because `houmao-cccc` adds zero third-party dependencies beyond core `houmao` (`httpx` and `PyYAML` are already core dependencies) and activates nothing unless explicitly configured, shipping it inside the single `Houmao` wheel lets users install all four CLIs (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) and the managed CCCC plugin with a single `uv tool install houmao` command.

## What Changes

- **BREAKING**: Retire the standalone `packages/houmao-cccc/` Python distribution and move `houmao_cccc` into the core repository source tree at `src/houmao_cccc/`, packaged alongside `src/houmao/` inside the single `Houmao` wheel and sdist.
- Expose `houmao-cccc` and `houmao-cccc-gateway` in `[project.scripts]` and register the `cccc` entry points in `[project.entry-points."houmao.gateway_plugins"]` and `[project.entry-points."houmao.managed_commands"]` directly in root `pyproject.toml`, while preserving lazy plugin loading (installation alone starts nothing and opens no CCCC connections) and clean package-boundary isolation (`houmao` core never imports `houmao_cccc` directly; `houmao_cccc` imports only supported public `houmao` interfaces).
- Remove the `houmao-cccc` editable path dependency and extra path arguments from root `pyproject.toml` Pixi workspace/task definitions (`format`, `lint`, `typecheck` operate on `src`), and remove manual `packages/houmao-cccc/src` `sys.path` workarounds from unit tests.
- Consolidate operator documentation from `packages/houmao-cccc/README.md` into `docs/reference/gateway/cccc.md` (and `examples/cccc-gateway/README.md`), update `AGENTS.md`, `docs/`, `README.md`, `docs/reference/release-publishing.md`, and packaged agent-facing system skills (`src/houmao/agents/assets/system_skills/public/**`) so active guidance teaches single-wheel `uv tool install houmao` installation instead of a separate `houmao-cccc` wheel.
- Update installed-wheel qualification (`scripts/qualification/cccc/installed.py` and `tests/integration/cccc/test_gateway_deployment.py`) and packaging tests (`tests/unit/test_packaging_entrypoints.py`, `tests/unit/gateway_plugins/`) to build, validate, and enforce boundaries for the single `Houmao` wheel while keeping external third-party plugin package support intact (`examples/gateway-plugin/` and `scripts/qualification/gateway-plugins/qualify.py`).

## Capabilities

### New Capabilities

(None. This change modifies packaging, discovery expectations, qualification, and documentation of existing capabilities without introducing a new capability domain.)

### Modified Capabilities

- `cccc-gateway-binding`: Update the distribution contract so the `Houmao` wheel ships `houmao-cccc-gateway`, `houmao-cccc`, the `cccc` gateway plugin, and managed command contributions directly while preserving passive-until-configured behavior and single-wheel installation on both service and client hosts.
- `cccc-chat`: Update installation and offline-help requirements to reflect that the `Houmao` distribution itself provides `houmao-cccc`, `houmao-cccc-gateway`, and `agents self chat` contributions without a separate optional wheel.
- `cccc-external-receiver`: Update reproducibility qualification requirements to verify unmodified stock CCCC against the single installed `Houmao` wheel rather than separate core and plugin wheels.
- `gateway-plugin-api`: Preserve third-party optional plugin package discovery and command contributions while updating the CCCC-specific separate-wheel scenario to reflect bundled passive-until-selected CCCC commands alongside independent third-party plugin packages.
- `agent-gateway-reference-docs`: Update compatibility and installation documentation requirements so the CCCC reference reflects bundled single-wheel installation while the plugin author guide continues documenting independent third-party packages.
- `docs-cli-reference`: Update the managed reference example requirement so readers find bundled `houmao-cccc` and `houmao-cccc-gateway` installed with `houmao` rather than as a separate optional distribution.

## Impact

- **Packaging & Metadata**: `pyproject.toml` (wheel/sdist `packages`/`only-include`, `[project.scripts]`, `[project.entry-points]`, Pixi dependencies/tasks); removal of `packages/houmao-cccc/`.
- **Source Layout**: `packages/houmao-cccc/src/houmao_cccc/` relocated to `src/houmao_cccc/` (keeping `houmao_cccc` as a distinct top-level package so imports across `houmao_cccc.*` remain unchanged and package-boundary tests can enforce one-way public-SDK imports).
- **Tests & Qualification**: `tests/unit/test_packaging_entrypoints.py`, `tests/unit/gateway_plugins/test_cccc_*.py`, `tests/integration/cccc/test_gateway_deployment.py`, `scripts/qualification/cccc/installed.py`, `scripts/qualification/cccc/README.md`, and new import-boundary + wheel-inventory unit tests.
- **Documentation & System Skills**: `AGENTS.md`, `README.md`, `docs/reference/gateway/{cccc,cccc-mail,plugins}.md`, `docs/reference/release-publishing.md`, `examples/cccc-gateway/README.md`, and `src/houmao/agents/assets/system_skills/public/**` references that previously described `houmao-cccc` as a separately installed wheel.
- **Upgrade / Migration Note**: Users upgrading an existing Python environment that previously installed both `houmao` and the retired `houmao-cccc` package must uninstall `houmao-cccc` (or run `uv tool install --reinstall houmao`) to avoid duplicate `cccc` entry-point ambiguity (`implementation_ambiguous`).
