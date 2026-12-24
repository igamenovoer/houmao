## Bundled `houmao-cccc` in the Core `Houmao` Wheel

Houmao 3.3.1 moves `houmao_cccc` from the retired `packages/houmao-cccc/` distribution into `src/houmao_cccc/` inside the single core `Houmao` wheel and source distribution. Installing Houmao with `uv tool install houmao` now installs all four executables (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) plus the `cccc` gateway plugin (`houmao.gateway_plugins`) and managed command (`houmao.managed_commands`) entry points in one shared environment without a second wheel or extra third-party dependencies. [CCCC Gateway Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/) · [Gateway Plugins](https://igamenovoer.github.io/houmao/reference/gateway/plugins/)

Core isolation and passive startup remain unchanged: `src/houmao/` never imports `houmao_cccc` directly, `src/houmao_cccc/` imports only supported public `houmao.gateway` interfaces (verified by unit AST boundary checks), and unconfigured gateways never import `houmao_cccc` or start CCCC workers. Independent third-party plugin distributions continue to work through the same entry-point contract.

## Documentation, Qualification, and Upgrade Notes

- **Consolidated CCCC operator reference.** Unique operator reference sections from the retired package README (profile JSON schema, client key generation, credential import, and the per-client-type grant catalog) now live in [CCCC Gateway Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/). Active public system skills, release docs, and CCCC qualification tooling (`scripts/qualification/cccc/installed.py`) are updated to target the single `Houmao` wheel.
- **Upgrading from a standalone `houmao-cccc` wheel.** If an environment retains an older standalone `houmao-cccc` wheel alongside `Houmao 3.3.1`, plugin discovery reports `implementation_ambiguous` for the duplicate `cccc` entry point. Uninstall the standalone package (`pip uninstall houmao-cccc`) or reinstall the tool (`uv tool install --reinstall houmao`).

## Installation

```bash
uv tool install 'houmao==3.3.1'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.1
```

[Compare v3.3.0 and v3.3.1](https://github.com/igamenovoer/houmao/compare/v3.3.0...v3.3.1)
