# Spec Delta

## MODIFIED Requirements

### Requirement: Compatibility Evidence Is Reproducible

Qualification SHALL demonstrate managed and standalone access to an unmodified upstream release through the same CCCC gateway. Record the version, immutable release or source identity, executable digest, client protocol, IPC capabilities, topology and observed results. The supported path SHALL require no patched binary, additional progress adapter, separate plugin wheel, or reference checkout.

#### Scenario: Fresh Checkout Builds the Qualified Service

- **WHEN** an operator follows the published procedure with stock CCCC and an installed `Houmao` wheel
- **THEN** both managed and standalone clients exchange chat and Mail via the shared CCCC gateway without Rust patch preparation, patched receiver grants, a separate CCCC plugin wheel, or client-side native access

#### Scenario: Compatible Service Is Unavailable During Qualification

- **WHEN** a qualification environment lacks the required stock daemon or fixtures
- **THEN** the report identifies failed setup or unexecuted checks and never substitutes a health response or stand-in pass
