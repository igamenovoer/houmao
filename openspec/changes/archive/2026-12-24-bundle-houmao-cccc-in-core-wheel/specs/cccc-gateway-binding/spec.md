# Spec Delta

## ADDED Requirements

### Requirement: CCCC Integration Ships in the Core Houmao Distribution

The `Houmao` distribution SHALL bundle `houmao-cccc-gateway`, `houmao-cccc`, the `cccc` gateway plugin, and `cccc` managed command contributions inside the single core wheel while keeping `houmao_cccc` isolated behind the public gateway SDK and entry points. Installing `Houmao` (`uv tool install houmao`) on service and client hosts SHALL require no CCCC patches, agent MCP edits, or second wheel, and SHALL start nothing unless explicitly configured.

#### Scenario: Single Installed Wheel Works Outside Its Source Checkout

- **WHEN** the `Houmao` wheel is installed in a fresh environment (such as `uv tool install houmao` or `pip install`) and an operator selects the `cccc` plugin or invokes `houmao-cccc` or `houmao-cccc-gateway`
- **THEN** all four executables (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) and the `cccc` entry points are available in that single environment from unrelated working directories
- **AND THEN** neither checkout paths nor a second CCCC wheel installation is required

#### Scenario: Installation Alone Does Not Connect

- **WHEN** `Houmao` is installed without a configured CCCC plugin instance or standalone profile invocation
- **THEN** no local CCCC binding is opened, `houmao_cccc` plugin implementation code is not imported by an unconfigured agent gateway, and no CCCC connection or worker starts

#### Scenario: Legacy Standalone Package Triggers Explicit Ambiguity

- **WHEN** an environment retains an older standalone `houmao-cccc` distribution alongside the bundled `Houmao` wheel and selects the `cccc` plugin
- **THEN** plugin discovery rejects the duplicate `cccc` entry point with `implementation_ambiguous` naming both distributions instead of picking an import-order winner

## REMOVED Requirements

### Requirement: CCCC Integration Is an Optional Installed Distribution

**Reason**: Shipping `houmao-cccc` as an unpublished separate wheel forced multi-step `uv tool install --with ... --with-executables-from` workflows despite adding zero third-party dependencies beyond core `Houmao`.

**Migration**: Install `Houmao` directly (`uv tool install houmao`) and uninstall any retired standalone `houmao-cccc` distribution from upgraded environments.
