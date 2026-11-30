# Spec Delta

## MODIFIED Requirements

### Requirement: Ordinary Event Presentation Can Project Explicit Visible Fields

The SDK SHALL distinguish quoted requests from typed inbox notices. The host SHALL render CCCC count notices from the canonical managed operations, within the smaller of 1,024 UTF-8 bytes and the host limit. The validated count and necessary instance selector SHALL be the only variable peer-specific inputs.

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
- **THEN** it renders the managed inbox, optional full-read, silent mark-read, and reply command templates from the declared operations
- **AND** the guide uses the same handle and pins the instance by selector or handle, fits the byte limit, and includes no bodies, previews, hashes, operation IDs, credentials, or per-message metadata

## ADDED Requirements

### Requirement: Installed Plugins Contribute Discoverable Managed Commands

An optional package SHALL be able to declare a static managed command contribution through the public SDK. Its command metadata SHALL reference the selected implementation’s authorized route and effect. Installation SHALL permit offline help. The host SHALL activate service operations only on explicitly selected compatible instances.

#### Scenario: Core and Optional Wheels Are Installed Separately

- **WHEN** a core-only installation opens manager help before the plugin wheel is installed
- **THEN** core help works and identifies the optional capability without importing or starting CCCC
- **AND** adding the matching wheel enables local command help without requiring a running gateway or Actor credentials

#### Scenario: A Contribution Conflicts or Its Service Is Unavailable

- **WHEN** a plugin declares conflicting operation metadata, or an installed client encounters an incompatible selected gateway contract
- **THEN** the affected contribution reports a typed failure, other supported operations remain discoverable, and no command dispatches under a different instance
- **AND** static help and protected live capability results distinguish installed syntax from actual service readiness
