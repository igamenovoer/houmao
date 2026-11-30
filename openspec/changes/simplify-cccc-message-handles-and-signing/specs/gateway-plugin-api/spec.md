# Spec Delta

## MODIFIED Requirements

### Requirement: Ordinary Event Presentation Can Project Explicit Visible Fields

The SDK SHALL distinguish a quoted request presentation from a typed inbox notice. For requests the host SHALL use one fence below a trusted header. For a CCCC chat inbox notice the host SHALL render only a validated unread count and fixed list, read, mark-as-read, and reply guidance using the selected instance. The host SHALL bound the entire encoded prompt and apply ordinary admission to either presentation. Confirmed notice handoff SHALL refer to its own dispatch and coverage watermark.

#### Scenario: A Projected Event Contains Private Correlation Metadata

- **WHEN** the plugin supplies a typed presentation and internal event or binding metadata
- **THEN** the host displays only the permitted fields for that presentation and keeps internal correlation outside the prompt
- **AND** a quoted request retains its host-authored header, current permissions, and one request fence

#### Scenario: Projected Text Resembles a Control or Envelope Field

- **WHEN** a projected content field includes gateway control text or characters resembling an envelope field or request fence delimiter
- **THEN** the host quotes those characters as data within the request fence and applies ordinary admission
- **AND THEN** the host renders only its own request fence boundary

#### Scenario: The Rendered Projection Exceeds the Limit

- **WHEN** a projection's final encoded prompt exceeds the gateway's finite event budget
- **THEN** validation fails explicitly before handoff and the agent receives no partial prompt

#### Scenario: A Notice Arrives With Unexpected Visible Fields

- **WHEN** a plugin attempts to include arbitrary text, a body, a message list, a URL, or caller-selected instructions in the typed inbox notice
- **THEN** the host rejects the invalid presentation before handoff and cannot fall back to dumping the generic event envelope

#### Scenario: A Busy Body Races the Notice

- **WHEN** the plugin observes readiness but the selected body becomes busy or its identity changes before ordinary dispatch
- **THEN** the normal readiness and identity checks settle the notice request according to available evidence
- **AND** the host neither interrupts the body nor enqueues a retry or acknowledges a CCCC message

#### Scenario: A Compact Notice Explains How to Clear One Entry

- **WHEN** the host delivers a count notice for a default or named CCCC instance
- **THEN** it shows how to list the selected inbox, read a selected handle, mark it as read with `houmao-cccc chat ack --handle HANDLE`, and reply using that same handle and a fresh operation ID
- **AND** the guide states that retrying the same reply reuses its operation ID and that reading or replying leaves the entry unread
- **AND** the entire UTF-8 prompt fits the lower of the gateway event budget and 1,024 bytes, independently of message volume and body size
- **AND** every command resolves to the intended instance by selector or handle without including message bodies, handles belonging to actual events, receipts, signatures, or per-message metadata

## ADDED Requirements

### Requirement: Status Observations Stay Outside Agent Notification Delivery

The CCCC integration SHALL keep vendor progress, explicit inbox ACKs, and sender status queries outside the gateway’s agent-facing notification path. Reconnection or replay of progress SHALL NOT create a new unread arrival, ordinary event submission, work request, or prompt. A new substantive native reply SHALL follow the ordinary recipient notice policy.

#### Scenario: A Recipient Publishes Progress While Its Sender Is Idle

- **WHEN** B records queued, presented, or processed evidence, the sender checks progress, or the adapter replays those records
- **THEN** neither peer receives an agent prompt or a new chat delivery from those actions

#### Scenario: A Busy Recipient Later Sees a Count Notice

- **WHEN** B’s gateway dispatches a count-only notice after several Send events arrive
- **THEN** admission confirms that notice and its coverage, with zero per-message presentation claims
- **AND** if B later opens one message, only evidence that the selected body actually entered B’s model input can establish presentation for that message
