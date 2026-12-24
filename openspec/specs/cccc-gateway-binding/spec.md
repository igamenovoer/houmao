# cccc-gateway-binding Specification

## Purpose

Define how an independently installed CCCC gateway integration binds a provisioned service Actor to one Houmao owner without changing the agent body or its email identities.

## Requirements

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

### Requirement: Binding Authority Comes From the Gateway Owner

The managed plugin SHALL verify that its persisted agent ID and selected instance agree with the CCCC gateway's enrolled owner and binding. The CCCC gateway SHALL enforce the same pinned identity for profile operations. Ordinary requests SHALL NOT override these values. Display names, email addresses and native sender strings SHALL confer no Houmao authority.

#### Scenario: Caller Attempts Sender Substitution

- **WHEN** an ordinary request supplies another owner, sender, Group or daemon selector
- **THEN** the gateway refuses it before making a native call

#### Scenario: Two Owners Use Distinct Actors

- **WHEN** two owners use different registrations on the same daemon
- **THEN** the CCCC gateway sends only as the corresponding verified Actor and scopes every handle, operation and private record to its binding

#### Scenario: A Group or Actor Is Replaced

- **WHEN** an old configuration names an ID with a different generation
- **THEN** the old owner loses access under that binding and cannot reuse its local authority or prior targeting information

### Requirement: CCCC Does Not Change Email Identity

Attaching, reconnecting, or removing CCCC SHALL preserve the agent ID, offline and online email slots, canonical mail identity, and email registration ownership. CCCC Actor addresses SHALL remain service-specific addresses outside those email slots.

#### Scenario: Agent Has Both Email Bindings and CCCC

- **WHEN** an agent with offline and online email attaches CCCC
- **THEN** both email bindings remain configured and canonical mail identity remains online-first
- **AND THEN** CCCC membership is reported separately

#### Scenario: CCCC Is the Only Communication Integration

- **WHEN** an agent with neither email slot configured attaches CCCC
- **THEN** its agent ID remains unchanged and canonical mail identity remains absent

### Requirement: Attachment Preserves the Running Body

Operators SHALL enable or replace a CCCC selection through the supported launch and recovery configuration. Recovery SHALL verify the saved body and the original CCCC registration before restoring continuity. The integration SHALL NOT launch, stop, restart, or reconfigure the agent body.

#### Scenario: Operator Adds CCCC to a Running Agent

- **WHEN** an operator requests CCCC for an existing body
- **THEN** supported gateway recovery respects the original selection and requires a gatewayed launch for an absent capability
- **AND** the plugin never converts a bare launch or restarts the body to add the integration

#### Scenario: Gateway Recovers a Running Agent

- **WHEN** a gatewayed launch selected the plugin and the same body and registration can be verified during recovery
- **THEN** gateway recovery preserves the body's PID and conversation
- **AND THEN** the body receives no new MCP configuration

#### Scenario: Ordinary Route Attempts Account Replacement

- **WHEN** an ordinary connection operation attempts to select another service, owner or Actor
- **THEN** it fails without changing active or persisted configuration
- **AND THEN** status identifies the need for operator-selected gateway reconfiguration

### Requirement: Attachment Uses Preprovisioned Membership

The CCCC gateway SHALL verify existing passive membership, Group state and selected generations at enrollment, connection, recovery and before sensitive operations. Both clients SHALL verify the returned binding. Ordinary requests SHALL NOT provision membership, mint grants, modify an Actor or acquire intake during a read-only recovery check.

#### Scenario: Selected Actor Does Not Exist

- **WHEN** the Group or Actor is absent or cannot be verified
- **THEN** the service reports a stale or unavailable binding without creating a replacement

#### Scenario: Matching Normal Credential Is Sufficient

- **WHEN** the operator enrolls a client against an existing eligible Actor
- **THEN** that client needs only its CCCC gateway credential and no native access, administrative credential or account mutation

#### Scenario: Recovery Verifies Continuity

- **WHEN** a relaunch attempts to reuse a surviving body
- **THEN** the original owner, registration and body must all verify before the prior authority can be restored
- **AND** the probe acquires no intake ownership and reads no messages

### Requirement: Credentials Are Explicit and Private

Each client SHALL read only its explicitly selected owner-private service credential. The agent gateway's caller credentials SHALL remain separate. Clients SHALL reject unsafe sources, credential-bearing URLs, request-supplied secrets and ambient fallback. Refresh SHALL revalidate the same owner, service, registration and permissions. Output SHALL omit secrets and private source paths.

#### Scenario: Credential Source Is Missing

- **WHEN** the selected document is missing, unsafe or disagrees with the gateway owner
- **THEN** that client stays unavailable even if another profile, CCCC home or historical token exists

#### Scenario: Rotated File Refers to Another Actor

- **WHEN** a refreshed document names a different Actor, installation or Group generation
- **THEN** the gateway rejects the replacement and cannot use the old references against it

#### Scenario: Same Binding Receives a New Token

- **WHEN** an operator rotates the enrolled CCCC gateway credential for the same principal and binding
- **THEN** the old key loses authority and the new key retains the registration's inbox, receipt access for that principal and observation scope

#### Scenario: The Direct CLI Selects an Explicit Actor Profile

- **WHEN** a caller runs `houmao-cccc --profile researcher chat members` without an agent gateway
- **THEN** the service verifies the enrolled client, returns public Actor facts only for its Group and omits credentials and private paths

#### Scenario: The Selection Is Unchanged

- **WHEN** a valid same-binding document is reloaded
- **THEN** the gateway revalidates native membership and preserves the existing observation and acknowledgment scope

#### Scenario: A Legacy Configuration Is Supplied

- **WHEN** the selection uses a receiver URL, progress endpoint or Actor grant
- **THEN** the client directs the operator to provision a new CCCC gateway binding without sending the legacy credential or printing secrets

### Requirement: Connection Lifecycle Is Supervised and Bounded

A configured instance SHALL support connect, disconnect, reconnect, and selected-source credential refresh. An unavailable service SHALL leave core gateway control available with bounded reconnect progress. Shutdown SHALL retire supervised workers and release the managed notice lease or let it expire. The CCCC gateway SHALL preserve unread and uncertain notice decisions.

#### Scenario: CCCC Is Unavailable at Gateway Startup

- **WHEN** the shared service or its private daemon cannot be reached
- **THEN** core gateway health and operator control become available independently
- **AND THEN** plugin status reports reconnecting or degraded state and bounded retry timing

#### Scenario: Gateway Shuts Down During Delivery

- **WHEN** the gateway stops with a notice in flight and unread chat pending
- **THEN** the old lease and workers retire, and the gateway preserves definite or uncertain notice outcomes
- **AND** the replacement reconciles count and notice evidence before notifying and can retrieve the retained entries

### Requirement: Binding State Contains No Retry Inbox

Agent gateways and profiles SHALL keep only scoped client metadata and request-local content. The CCCC gateway SHALL preserve registration-specific unread and acknowledgment decisions across verified restarts. Durable state SHALL exclude message bodies, rendered notices and retry jobs. Loss of required metadata SHALL remain visible.

#### Scenario: Instance Name Is Reused for Another Actor

- **WHEN** operator configuration selects another Actor under an existing instance name
- **THEN** old references fail and the new selection gets a separate state scope

#### Scenario: Rejected Event Is Followed by Gateway Restart

- **WHEN** ordinary dispatch was refused before exposure
- **THEN** recovery keeps no body or deferred dispatch job and can evaluate a fresh count only under current authority

#### Scenario: The Gateway Reaches Its Staging Budget

- **WHEN** native traffic exceeds the gateway's bounded observation capacity
- **THEN** the gateway reconciles using native pages or reports incomplete coverage without silently dropping eligible work

#### Scenario: Coordination State Is Lost

- **WHEN** a previously enrolled binding lacks a verifiable state record
- **THEN** the gateway reports recovery required and avoids automatic historical notification or invented acknowledgment

### Requirement: Operational Projections Are Safe and Independent

Host status SHALL remain readable without provider calls. Plugin binding and capability projections SHALL separate configuration presence, connection health, protocol compatibility, and receiver readiness. Default diagnostics SHALL exclude credentials, credential paths, message bodies, and raw provider exceptions.

#### Scenario: Provider Error Contains Private Material

- **WHEN** a provider failure includes a token or message in its error text
- **THEN** status and logs expose a sanitized code and safe operational metadata only

#### Scenario: Plugin Connection Fails

- **WHEN** CCCC disconnects while offline or online email remains available
- **THEN** CCCC reports its own failure without hiding email status or failing core gateway health

### Requirement: Gateway Exposure Retains Existing Listener Policy

Agent gateway listener and activation rules SHALL remain in force. Both client types SHALL initiate authenticated requests to a pinned CCCC gateway endpoint. Non-loopback endpoints SHALL require verified HTTPS. Explicit numeric loopback HTTP SHALL require the same authentication. Clients SHALL reject redirects and insecure remote URLs. Only the CCCC gateway SHALL select its private upstream.

#### Scenario: Remote Service Is Used From a Local Gateway

- **WHEN** a loopback agent gateway selects a remote CCCC gateway over HTTPS
- **THEN** polling, subscriptions and explicit operations use outbound connections under the configured base path without callbacks or native endpoint discovery

#### Scenario: A Remote Connection Cannot Be Verified

- **WHEN** a client is configured with remote plaintext HTTP, encounters an invalid certificate or receives a redirect
- **THEN** it refuses insecure or redirected access without forwarding credentials or retrying through another transport

#### Scenario: Gateway Uses an Unsupported Broad Listener

- **WHEN** gateway settings fail deployment validation
- **THEN** binding reads, workers and intake remain inactive

#### Scenario: Gateway Uses a Validated Broader Listener

- **WHEN** an authorized caller invokes a supported operation through a valid broader gateway listener
- **THEN** the plugin applies normal owner, operation and readiness checks and calls only the selected CCCC gateway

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
- **THEN** the reconciled result includes the peer’s currently available messages, with no wait for a notice

### Requirement: Authorized Discovery Identifies the Selected CCCC Actor

Authorized discovery SHALL identify the selected profile or managed instance, its CCCC gateway binding, Group and Actor generations, service protocol and effective operations. Discovery SHALL omit private paths, launch configuration, credentials and arbitrary native operation access.

#### Scenario: The Agent Discovers Its CCCC Identity for a Direct Call

- **WHEN** a verified caller requests CCCC identity information to prepare a direct call
- **THEN** the result names the bound registration and available gateway operations without disclosing native access or credentials

#### Scenario: A Caller Requests Discovery Without Permission

- **WHEN** the selected instance action is unauthorized
- **THEN** the gateway refuses before exposing registration details

#### Scenario: A Discovered API Requires Broader Authority

- **WHEN** a caller asks discovery to select an ungranted action or an administrative native operation
- **THEN** the gateway rejects that request without opening another authority path or exposing credentials

#### Scenario: A Bare or Dead Gateway Is Selected

- **WHEN** an agent attempts a managed CCCC operation without a live gateway
- **THEN** the manager reports unavailability or required relaunch without selecting a profile or contacting CCCC directly
- **AND** a separately invoked enrolled profile remains independent of the agent gateway's lifecycle

### Requirement: Explicit Client Enrollment Binds One Principal to One Registration

Only the authorized CCCC gateway admin API SHALL enroll a client, binding its distinct public key to a principal, client type, allowed actions and one registration. The binding SHALL pin a Houmao owner, CCCC installation, Group ID and generation, and Actor ID and generation. The service SHALL authenticate each ordinary request, restrict it to that binding and deny ungranted actions. Client enrollment SHALL grant no admin membership.

#### Scenario: A Profile and a Managed Client Share an Owner

- **WHEN** an authorized admin API caller enrolls two clients for the same owner and registration with different action sets
- **THEN** each can perform only its own granted actions and both see the same registration's inbox
- **AND** neither credential permits inspecting the other's private operations or substituting a different owner

#### Scenario: A Client Credential Is Revoked

- **WHEN** an authorized admin API caller revokes an enrollment with outstanding proofs or a live subscription
- **THEN** the service rejects further operations under that enrollment, retires the subscription and fences its managed lease
- **AND** a separately enrolled client retains its own permitted access

#### Scenario: A Standalone Client Requests Managed Authority

- **WHEN** a profile uses its ordinary client credential to ask for notification control, automatic observation submission, operator recovery or enrollment changes
- **THEN** the service rejects that action even if the same owner also has a managed client or administration is open

#### Scenario: An Open Enrollment Continues After Administration Closes

- **WHEN** a caller enrolls managed and standalone clients while the roster is empty and another caller registers the first admin key
- **THEN** both clients continue with their existing keys, bindings, allowed actions, inboxes and receipts without reapproval
- **AND** an otherwise valid client challenge, stream and managed lease survive the admin change
- **AND** a restart preserves both enrollments and the keyed admin roster while the clients establish fresh connections

#### Scenario: A Registration Claim Is Invalid

- **WHEN** an enrollment uses an unknown or retired binding, a duplicate active client key, a reused enrollment ID or an action outside the selected client type
- **THEN** the gateway rejects it before granting any permission and leaves earlier enrollments unchanged

### Requirement: Client Changes Take Effect on the Running Gateway

An authorized admin API caller SHALL be able to replace the explicit action set, rotate a public key or revoke an enrollment. The gateway SHALL recheck current enrollment, binding and permission before a protected handoff or further stream disclosure. Each change SHALL invalidate superseded authority without changing the principal, client type, registration, other clients or recorded outcomes. A revoked enrollment SHALL remain revoked.

#### Scenario: A Permission Is Withdrawn While a Request Waits

- **WHEN** a managed client's send or stream permission is removed before the pending handoff or next disclosure
- **THEN** the old permission cannot authorize that effect and affected streams and leases retire
- **AND** new requests can still use retained actions and a completed handoff retains its original outcome

#### Scenario: A Key Is Rotated

- **WHEN** an authorized caller replaces an enrolled public key for the same client
- **THEN** the old key, outstanding proofs and subscriptions lose authority immediately
- **AND** the new key can reconcile the original caller's operations under its current permissions without restarting the gateway

#### Scenario: A Caller Tries to Repurpose a Client

- **WHEN** a caller tries to change the principal, client type or binding through a grant or key update, or to rotate a revoked credential
- **THEN** the gateway refuses the update and preserves the old enrollment history

### Requirement: Live Binding Management Respects Native Registration Identity

Binding creation SHALL verify an existing eligible passive Actor and pin its Group and Actor generations before admitting clients. The gateway SHALL record the initial observation boundary once per registration. Retirement SHALL disable dependent client authority and intake without modifying CCCC membership, erasing coordination records or interrupting other bindings.

#### Scenario: A New Actor Is Bound While Other Clients Are Active

- **WHEN** an authorized admin API caller binds an eligible Actor with existing history
- **THEN** clients can enroll and use it on the running service without receiving historical chat as new arrivals
- **AND** other registrations keep their intake leases and observation boundaries

#### Scenario: The Native Registration Cannot Be Verified

- **WHEN** the Actor is missing, unsafe, from a different generation or already bound to another owner
- **THEN** the gateway refuses the binding without publishing partial access, creating an Actor or launching a process

#### Scenario: A Binding Is Retired During Managed Intake

- **WHEN** an authorized caller retires the binding
- **THEN** dependent credentials, pending proofs, handles, streams and leases lose authority
- **AND** a later binding cannot inherit those credentials or transfer the old registration's evidence to another owner or generation
- **AND** restoring access for the same owner and registration preserves its unread and notice history and requires fresh client enrollment

### Requirement: Standalone Profiles Select Only the Shared Service

`houmao-cccc --profile NAME` SHALL resolve one explicit owner-private profile with the CCCC gateway endpoint, a private credential reference and expected binding identity. It SHALL work outside managed runtimes without an agent gateway. The profile SHALL supply no native daemon path, CCCC token, receiver grant or sender authority. Missing or inconsistent selection SHALL fail without automatic discovery.

#### Scenario: A Standalone Caller Has No Agent Gateway

- **WHEN** an independently launched agent selects its enrolled profile without a managed runtime, agent ID argument or CCCC home
- **THEN** the CLI verifies the selected service and binding, performs the permitted operation and exits without starting a gateway, worker or agent

#### Scenario: A Profile Is Edited to Point Elsewhere

- **WHEN** a profile changes its expected owner, Group, Actor, generation or service identity without matching enrollment
- **THEN** the operation fails before accessing message content or making a native mutation
- **AND** the CLI cannot authorize the new target by copying identifiers from a different profile

#### Scenario: The Shared Service Is Down

- **WHEN** a standalone client or managed plugin cannot reach the CCCC gateway
- **THEN** the client reports unavailability or an uncertain in-flight outcome and never tries another profile, CCCC Web, a daemon socket or a native CLI
