# Spec Delta

## MODIFIED Requirements

### Requirement: Installed Plugins Contribute Discoverable Managed Commands

Both bundled integrations and separately installed third-party packages SHALL be able to declare static managed command contributions through the public SDK (`houmao.managed_commands`). Command metadata SHALL reference the selected implementation's authorized route and effect. Installation SHALL permit offline help without starting services or requiring credentials. The host SHALL activate service operations only on explicitly selected compatible instances.

#### Scenario: Core and Optional Wheels Are Installed Separately

- **WHEN** a `Houmao` installation opens manager help before an independent third-party optional plugin wheel is installed
- **THEN** core help works without importing or starting any unconfigured plugin
- **AND** adding a matching third-party optional plugin wheel enables its local command help offline without requiring a running gateway or service credentials

#### Scenario: Bundled CCCC Commands Stay Passive Until Configured

- **WHEN** a fresh `Houmao` installation opens `houmao-mgr agents self --help` without configuring a CCCC instance or credentials
- **THEN** offline help lists the bundled `chat` and `cccc-mail` command groups without starting any CCCC connection, worker, or gateway plugin lifespan
- **AND** live execution requires an explicitly configured compatible instance on a live agent gateway

#### Scenario: A Contribution Conflicts or Its Service Is Unavailable

- **WHEN** a plugin declares conflicting operation metadata, or an installed client encounters an incompatible selected gateway contract
- **THEN** the affected contribution reports a typed failure, other supported operations remain discoverable, and no command dispatches under a different instance
- **AND** static help and protected live capability results distinguish installed syntax from actual service readiness
