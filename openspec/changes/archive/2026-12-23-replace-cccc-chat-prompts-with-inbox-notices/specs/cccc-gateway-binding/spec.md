# Spec Delta

## MODIFIED Requirements

### Requirement: Connection Lifecycle Is Supervised and Bounded

A configured instance SHALL support connect, disconnect, reconnect, and selected-source credential refresh. An unavailable service SHALL leave core gateway control available with bounded reconnect progress. Shutdown SHALL revoke the intake lease, retire supervised resources, and reconcile any started notice with CCCC. The provider owns unread messages across these transitions.

#### Scenario: CCCC Is Unavailable at Gateway Startup

- **WHEN** the configured CCCC endpoint cannot be reached
- **THEN** core gateway health and operator control become available independently
- **AND THEN** plugin status reports reconnecting or degraded state and bounded retry timing

#### Scenario: Gateway Shuts Down During Delivery

- **WHEN** the gateway stops with a notice in flight and unread entries in CCCC
- **THEN** the old lease and workers retire, and CCCC preserves definite or uncertain notice outcomes
- **AND** the replacement reconciles count and notice evidence before notifying and can retrieve the retained entries

### Requirement: Binding State Contains No Retry Inbox

Private durable gateway state SHALL contain only connection and observation metadata scoped to owner, runtime, instance, and binding. The gateway SHALL keep bounded notice observations and request-local body pages. CCCC SHALL own unread membership and acknowledgment decisions. Same-registration credential rotation preserves recipient state. Actor or endpoint replacement invalidates prior targeting authority.

#### Scenario: Instance Name Is Reused for Another Actor

- **WHEN** operator configuration selects another Actor under an existing plugin instance name
- **THEN** the replacement receives a different binding state scope
- **AND THEN** old references cannot read, reply, or mutate through the replacement

#### Scenario: Rejected Event Is Followed by Gateway Restart

- **WHEN** an event was refused and the gateway later restarts with the same binding
- **THEN** local state contains no event body or deferred dispatch job

#### Scenario: The Gateway Reaches Its Staging Budget

- **WHEN** the provider outpaces the gateway’s bounded notice intake
- **THEN** the gateway coalesces or resynchronizes from CCCC’s authoritative count and watermark
- **AND** a subsequent inbox request can find retained work beyond the gateway’s last observation

### Requirement: Delivery Settings Apply Per CCCC Instance

`houmao-mgr` launch options and authorized `GET` and `PUT /v1/plugins/{instance}/delivery` SHALL select and inspect revision-checked per-instance settings. Transport and timing settings SHALL control automatic notice eligibility. Authorized inbox and detail reads SHALL be available independently of the polling interval, push window, and body readiness.

#### Scenario: An Operator Starts Two CCCC Instances

- **WHEN** an operator launches a gateway and supplies delivery options for one of its two CCCC instances
- **THEN** the selected instance uses its launch settings and the other uses its own configured settings
- **AND THEN** an instance with no delivery settings defaults to push with the `asap` policy

#### Scenario: An Operator Inspects the Effective Settings

- **WHEN** an authorized caller reads the delivery settings for a selected instance
- **THEN** the gateway reports desired and effective settings, the settings revision, and transition status

#### Scenario: An Operator Configures Pull or Push

- **WHEN** an authorized caller sets the instance to `pull` or `push` using its current settings revision
- **THEN** pull uses a positive finite scheduled interval and push selects `asap` or `batch`
- **AND THEN** push `batch` accepts a positive finite quiet interval and maximum wait with the quiet interval at most the maximum wait
- **AND THEN** the resulting live settings apply only to that instance under its current binding

#### Scenario: A Settings Update Is Invalid or Unauthorized

- **WHEN** a caller supplies a stale revision, a transport unsupported by the provider, invalid timing, or lacks the management action on the selected instance
- **THEN** the gateway returns the applicable conflict, compatibility, validation, or authorization error and preserves the prior settings

#### Scenario: An Operator Changes Delivery Transport

- **WHEN** an authorized update changes push to pull or pull to push
- **THEN** the gateway reports the transition, fences the old intake generation and reconciles in-flight notice evidence
- **AND** unread entries remain available and confirmed coverage cannot become eligible solely from the switch

#### Scenario: An Operator Edits a Live Push Policy

- **WHEN** an operator changes timing with an open notice window
- **THEN** the existing window closes under the previous settings, the new policy applies to subsequent arrivals, and pending coverage is coalesced before dispatch

#### Scenario: A Push Burst Has a Finite Notification Window

- **WHEN** push uses the batch policy and the first new arrival opens a window
- **THEN** notice eligibility occurs at the earlier of the quiet interval after the last new arrival or maximum wait after the first
- **AND** a repeated observation does not extend either deadline, and a busy body receives the refreshed count only after ordinary admission

#### Scenario: A Peer Checks Between Scheduled Polls

- **WHEN** a peer queries the inbox before the next scheduled gateway poll
- **THEN** the provider-backed result includes the peer’s currently available messages, with no wait for a notice
