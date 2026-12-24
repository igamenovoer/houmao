# Design

## Context

See `proposal.md` for motivation. Currently, `houmao_cccc` lives in an independent Hatchling package under `packages/houmao-cccc/` (`pyproject.toml`, `README.md`, `src/houmao_cccc/`), while root `pyproject.toml` builds only `src/houmao/` and `.github/workflows/pypi-release.yml` publishes only the root `Houmao` distribution to PyPI. All third-party runtime dependencies of `houmao-cccc` (`httpx>=0.28,<0.29` and `PyYAML>=6,<7`) are already core dependencies in root `pyproject.toml`.

Inside `Houmao`, gateway plugin discovery (`src/houmao/gateway/plugins/discovery.py`) and managed command discovery (`src/houmao/gateway/plugins/commands.py`) use standard `importlib.metadata.entry_points()` lookups on `houmao.gateway_plugins` and `houmao.managed_commands`. Discovery imports a plugin implementation only when explicitly configured on a gateway instance, and rejects duplicate entry points for the same implementation name with `implementation_ambiguous`.

## Goals / Non-Goals

**Goals:**

- Make `uv tool install houmao` (and `pip install houmao`) install all four CLIs (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) plus the `cccc` gateway plugin and managed command contributions in one tool environment with zero extra flags.
- Preserve architectural isolation between `houmao` and `houmao_cccc`: keep `houmao_cccc` as a distinct top-level package behind the public `houmao.gateway.plugins` SDK and `importlib.metadata` entry points, with zero direct `houmao -> houmao_cccc` imports and zero runtime side effects when CCCC is unconfigured.
- Keep third-party independent plugin distribution support (`examples/gateway-plugin/`, `scripts/qualification/gateway-plugins/qualify.py`) completely intact.
- Retire `packages/houmao-cccc/` cleanly and eliminate duplicate packaging metadata, manual `sys.path` test hacks, and broken `packages/houmao-cccc/README.md` references.

**Non-Goals:**

- Changing CCCC wire protocol, gateway HTTP routes, SQLite schema, authentication, or CLI flags on `houmao-cccc`, `houmao-cccc-gateway`, or `houmao-mgr agents self chat|cccc-mail`.
- Publishing a second PyPI project or maintaining a compatibility shim wheel for `houmao-cccc`.
- Coupling `houmao` core modules directly to `houmao_cccc` internals or auto-enabling CCCC on unconfigured gateways.

## Decisions

### 1. Keep `houmao_cccc` as a sibling top-level package at `src/houmao_cccc/`

- **Choice**: Move `packages/houmao-cccc/src/houmao_cccc/` to `src/houmao_cccc/` and include both `src/houmao` and `src/houmao_cccc` in root `pyproject.toml` (`[tool.hatch.build.targets.wheel]` and `[tool.hatch.build.targets.sdist]`).
- **Rationale**:
  - Preserves all existing `import houmao_cccc...` paths across ~30 source modules and ~20 unit/integration test files without gratuitous renaming.
  - Maintains a sharp, statically enforceable architectural boundary: an AST-based unit test can assert that `src/houmao/**` never imports `houmao_cccc` and `src/houmao_cccc/**` imports only supported public `houmao` surfaces (`houmao.gateway.plugins`, etc.).
  - Lets `ruff format`, `ruff check`, and `mypy src` cover both packages automatically with a single `src` target (simplifying Pixi tasks and `.github/workflows/pypi-release.yml` with no extra build steps).
- **Alternative considered**: Moving into `src/houmao/cccc/`. Rejected because it forces invasive import rewrites across code and tests while weakening the visible boundary between core Houmao and the gateway plugin SDK consumer.

### 2. Register CCCC scripts and plugin entry points in root `pyproject.toml`

- **Choice**: Declare in root `pyproject.toml`:
  - `[project.scripts]`: add `houmao-cccc = "houmao_cccc.cli:main"` and `houmao-cccc-gateway = "houmao_cccc.server:main"` alongside `houmao-mgr` and `houmao-passive-server`.
  - `[project.entry-points."houmao.gateway_plugins"]`: `cccc = "houmao_cccc.definition:definition"`.
  - `[project.entry-points."houmao.managed_commands"]`: `cccc = "houmao_cccc.managed:commands"`.
- **Rationale**:
  - `uv tool install houmao` automatically exposes all four scripts on `PATH` inside a single shared venv where `houmao-mgr` discovers `houmao.gateway_plugins` and `houmao.managed_commands` natively.
  - Because `load_plugin_definition("cccc")` inspects entry points lazily, installing `houmao` without configuring a `cccc` plugin instance still never imports `houmao_cccc.plugin` or starts any CCCC worker.
  - Preserves `distribution = "Houmao"` and `distribution_version = <houmao version>` provenance in `LoadedPluginDefinition` and keeps `houmao_cccc` automatically version-aligned with every `Houmao` release.
- **Alternative considered**: Keeping `packages/houmao-cccc` as a second PyPI package with a `houmao[cccc]` extra. Rejected per user choice (Option 2) because `uv tool install` would still require `--with-executables-from houmao-cccc` and a second PyPI trusted-publisher workflow despite adding zero extra dependencies.

### 3. Retire `packages/houmao-cccc/` and consolidate its operator guide under `docs/reference/gateway/`

- **Choice**: Remove `packages/houmao-cccc/` completely after migrating its source to `src/houmao_cccc/` and merging any unique operator reference sections from `packages/houmao-cccc/README.md` (specifically the client key generation, credential import, profile JSON schema, and per-client-type grant catalog examples verified by `tests/unit/gateway_plugins/test_cccc_admin_client.py`) into `docs/reference/gateway/cccc.md`.
- **Rationale**:
  - Avoids stale dual sources of truth (`packages/houmao-cccc/README.md` vs `docs/reference/gateway/cccc.md`) and dead relative links once `packages/houmao-cccc/` is deleted.
  - Keeps `docs/reference/gateway/cccc.md` as the single canonical operator guide, published on GitHub Pages with every release, and updates `test_cccc_admin_client.py` to validate the grant catalog table directly against `docs/reference/gateway/cccc.md`.
  - `AGENTS.md` is updated so `src/houmao_cccc/` is documented under `distro` and `packages/` is no longer described as hosting `packages/houmao-cccc/`.

### 4. Simplify wheel qualification and enforce single-wheel packaging invariants

- **Choice**:
  - Update `scripts/qualification/cccc/installed.py` and `tests/integration/cccc/test_gateway_deployment.py` to build and install the single `houmao-*.whl` wheel rather than requiring separate `houmao-*.whl` + `houmao_cccc-*.whl` wheels.
  - Update `tests/unit/test_packaging_entrypoints.py` to assert all four retained console scripts (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) and both bundled `cccc` entry points while still asserting retired `houmao-server` and `houmao-cli` remain absent.
  - Remove `packages/houmao-cccc/src` `sys.path` insertion helpers from `tests/unit/gateway_plugins/test_cccc_*.py`.
  - Add a unit test verifying: (a) `src/houmao/**` contains no direct imports of `houmao_cccc` and `src/houmao_cccc/**` imports only public `houmao` interfaces, and (b) `pyproject.toml` wheel/sdist inventories include `src/houmao` and `src/houmao_cccc` while excluding non-distro trees and secrets.
  - Update `scripts/qualification/gateway-plugins/qualify.py` only if needed (already uses `examples/gateway-plugin/`, not `packages/houmao-cccc/`, so third-party plugin wheel qualification continues unchanged).

## Risks / Trade-offs

- **Stale `houmao-cccc` package in upgraded environments** -> Mitigation: Existing `discovery.py` already fails closed with `implementation_ambiguous` naming both `Houmao` and `houmao-cccc` distributions; document uninstalling `houmao-cccc` (or running `uv tool install --reinstall houmao`) in `docs/reference/gateway/cccc.md`, `docs/reference/release-publishing.md`, and release upgrade notes.
- **Accidental coupling between `houmao` core and `houmao_cccc`** -> Mitigation: Keep `src/houmao_cccc/` as a sibling package loaded strictly through `importlib.metadata` entry points and enforce one-way import hygiene in a dedicated unit test.
- **Broken internal links to `packages/houmao-cccc/README.md`** -> Mitigation: Update all active links in `docs/`, `examples/`, `scripts/`, `README.md`, and `src/houmao/agents/assets/system_skills/public/**`, and gate with `pixi run docs-build` (`mkdocs build --strict`).
- **Pre-existing unit tests assuming `distribution == "houmao-cccc"`** -> Mitigation: Audit all `tests/unit/gateway_plugins/` and `tests/integration/cccc/` assertions during implementation; synthetic unit-test fixtures that construct fake `LoadedPluginDefinition` records may keep synthetic names, while real entry-point/wheel tests assert `Houmao`.

## Migration Plan

1. Relocate `packages/houmao-cccc/src/houmao_cccc/` to `src/houmao_cccc/` and update root `pyproject.toml` packaging, entry points, scripts, and Pixi config (`pixi install` to refresh editable metadata and remove the old `houmao-cccc` editable dist-info from `.pixi`).
2. Consolidate `packages/houmao-cccc/README.md` content into `docs/reference/gateway/cccc.md`, remove `packages/houmao-cccc/`, and update all active docs, examples, `AGENTS.md`, and packaged public system skills.
3. Update unit, integration, and qualification suites, then verify with `pixi run format`, `pixi run lint`, `pixi run typecheck`, `pixi run docs-build`, `pixi run test`, `pixi run build-dist`, `pixi run check-dist`, and a clean venv install test confirming `houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, and `houmao-cccc-gateway` all work from the built `houmao-*.whl` with zero source-checkout imports.
4. For end users upgrading from an environment where an older standalone `houmao-cccc` wheel was installed: run `pip uninstall houmao-cccc` (or `uv tool install --reinstall houmao`) so only the bundled `Houmao` entry points exist.
