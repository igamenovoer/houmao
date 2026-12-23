# Spec Delta

## ADDED Requirements

### Requirement: The CCCC Plugin Separates Caller and Service Authority

The managed CCCC plugin SHALL require an authenticated caller with the host's exact instance action for caller-initiated data and control operations. It SHALL use its own enrolled credential to contact the CCCC gateway and preserve caller attribution separately. A managed worker SHALL use only its permitted background actions. No caller SHALL obtain the service credential, raw native access or another instance's state.

#### Scenario: An Anonymous Caller Reaches an Open Agent Gateway

- **WHEN** host policy admits an anonymous caller to a CCCC action under an empty administrator roster
- **THEN** the plugin refuses to act as the owner before calling the CCCC gateway
- **AND** the host's general admission policy, safe host status and unrelated plugins remain unchanged

#### Scenario: An Authenticated Caller Lacks a Service Grant

- **WHEN** the host authorizes the caller but the CCCC gateway denies the requested action for the enrolled plugin
- **THEN** the operation fails without borrowing another instance's authority or selecting a standalone credential

#### Scenario: A Background Worker Observes a Notice

- **WHEN** a supervised plugin worker receives a scoped update under its current managed lease
- **THEN** it can refresh the count and request ordinary dispatch without impersonating a managed-self caller
- **AND** only a verified addressed self report can establish agent-reported processing

#### Scenario: Two Clients Coordinate One Delivery

- **WHEN** a recipient acknowledges a message through a profile while an agent gateway is active
- **THEN** the plugin observes the updated count through the shared service without opening its database or the profile's private files

## MODIFIED Requirements

### Requirement: Private State Follows Stable Service Binding Identity

Private plugin state SHALL remain contained within its owner, runtime, instance, implementation, and stable service-binding scope. Gateway restarts and credential rotation SHALL preserve that scope. Replacing the service/account binding SHALL NOT reuse the previous binding's cursor. Private state SHALL NOT serve as a message cache or retry spool. The CCCC plugin SHALL use the authenticated service for shared state and keep its handles, traces and keys private.

#### Scenario: Gateway Restart Preserves a Service Cursor

- **WHEN** the same configured binding restarts in another gateway process
- **THEN** it recovers its binding-scoped configuration and reconciles its saved observation position with the CCCC gateway's authoritative state
- **AND THEN** process IDs and package load order do not create a fresh binding

#### Scenario: Instance Name Is Reused for Another Account

- **WHEN** configuration reuses an instance name for a different authenticated service/account binding
- **THEN** the new binding receives separate private state
- **AND THEN** the previous account's cursor or sender identity is not reused for the replacement

#### Scenario: Plugin State Path Escapes Its Scope

- **WHEN** a requested plugin-state path would traverse outside its binding root or follow a symlink outside it
- **THEN** scoped state access rejects the path without touching the escaped target

### Requirement: Status Observations Stay Outside Agent Notification Delivery

The CCCC integration SHALL keep Houmao progress recorded by the shared CCCC gateway, explicit inbox ACKs, and sender status queries outside the gateway’s agent-facing notification path. Reconnection or replay of progress SHALL NOT create a new unread arrival, ordinary event submission, work request, or prompt. A new substantive native reply SHALL follow the ordinary recipient notice policy.

#### Scenario: A Recipient Publishes Progress While Its Sender Is Idle

- **WHEN** B records queued, presented, or processed evidence, the sender checks progress, or a gateway reconciles those records
- **THEN** neither peer receives an agent prompt or a new chat delivery from those actions

#### Scenario: A Busy Recipient Later Sees a Count Notice

- **WHEN** B’s gateway dispatches a count-only notice after several Send events arrive
- **THEN** admission confirms that notice and its coverage, with zero per-message presentation claims
- **AND** if B later opens one message, only evidence that the selected body actually entered B’s model input can establish presentation for that message
