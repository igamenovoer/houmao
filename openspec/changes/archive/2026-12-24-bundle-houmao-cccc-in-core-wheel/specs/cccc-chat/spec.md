# Spec Delta

## MODIFIED Requirements

### Requirement: Chat Operations Use the Selected Plugin Namespace

The bundled CCCC integration SHALL contribute ordinary managed chat to `houmao-mgr agents self chat` and the selected `/v1/plugins/{instance}/chat` namespace through the public gateway plugin and managed command entry points. The host SHALL verify managed self and its configured owner. Standalone callers SHALL select an enrolled profile explicitly. Both paths SHALL use the shared CCCC gateway.

#### Scenario: Agent Sends Through Its Local Gateway

- **WHEN** a peer sends using `houmao-mgr agents self chat send --to B --text TEXT`
- **THEN** the owning gateway uses its configured Actor to create one native Send and returns the stored status, handle, and operation ID

#### Scenario: Two Plugin Instances Use the Same Relative Routes

- **WHEN** distinct CCCC instances expose their chat operations
- **THEN** host-assigned instance namespaces keep their URLs and state independent

#### Scenario: Agent Sends Directly Without a Running Gateway

- **WHEN** an agent without an agent gateway sends under a valid standalone profile
- **THEN** the CCCC gateway authenticates the profile and submits the authorized native send
- **AND** the manager continues to require a live agent gateway and never switches to that profile

### Requirement: The Installed CCCC CLI Explains Common Commands

The `Houmao` distribution SHALL ship `houmao-cccc`, `houmao-cccc-gateway`, and the `cccc` plugin and managed command contributions in the core wheel. Offline help SHALL identify managed operations and `--profile NAME` operations separately. The retired `--direct-profile` path SHALL grant no direct access to CCCC.

#### Scenario: Operator Checks an Installed Build

- **WHEN** a clean environment installs the `Houmao` wheel outside the source tree
- **THEN** the package version is available through `Houmao` distribution metadata and `houmao-mgr` advertises the `cccc` managed commands offline
- **AND** `houmao-cccc` and `houmao-cccc-gateway` provide offline help without a live service, credentials, an installed native CCCC client, or a second wheel

#### Scenario: Agent Looks Up Common Gateway Commands

- **WHEN** a caller opens `houmao-mgr agents self chat --help`
- **THEN** members, inbox, history, preview, get-body, send, reply, mark-read, mark-processed and progress explain their effects and return classes
- **AND** direct pull, native receipt selectors and administrative operations are absent

#### Scenario: An Independent Caller Checks Profile Help

- **WHEN** a caller runs `houmao-cccc chat --help` without a configured profile
- **THEN** help shows a named profile send, inbox, reply, progress and reconciliation example and distinguishes the required CCCC gateway from an optional agent gateway
- **AND** it advertises explicit reads without managed notifications, receiver leases or raw provider credentials

#### Scenario: Agent Checks Which Receipt Target to Supply

- **WHEN** a caller requests progress help
- **THEN** usage shows `progress HANDLE [--recipient ACTOR]` and explains how to obtain a current handle
