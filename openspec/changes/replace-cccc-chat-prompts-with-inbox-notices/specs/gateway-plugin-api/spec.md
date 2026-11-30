# Spec Delta

## MODIFIED Requirements

### Requirement: Ordinary Event Presentation Can Project Explicit Visible Fields

The SDK SHALL distinguish a quoted request presentation from a typed inbox notice. For requests the host SHALL use one fence below a trusted header. For a CCCC chat inbox notice the host SHALL render only a validated unread count and fixed list, read, and reply guidance using the selected instance. The host SHALL bound the entire encoded prompt and apply ordinary admission to either presentation.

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
