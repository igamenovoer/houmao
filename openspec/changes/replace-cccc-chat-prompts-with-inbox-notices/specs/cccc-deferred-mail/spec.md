# Spec Delta

## MODIFIED Requirements

### Requirement: Mail Notices Remain Deferred and Ordinary

CCCC Mail notices SHALL retain their qualified content-free, immediate ordinary-admission policy. The gateway SHALL process them independently of chat inbox notification timing, unread state, and receipts. Only an explicit consuming Mail read SHALL advance its cursor. Refused Mail notices SHALL follow the native Mail policy independently of chat recovery.

#### Scenario: Notice Arrives While Body Is Busy

- **WHEN** a CCCC Mail notice reaches a busy body
- **THEN** it reports the ordinary readiness refusal without queueing or reading the batch
- **AND THEN** later body readiness alone does not replay that notice

#### Scenario: Notice Reaches a Ready Body

- **WHEN** a valid content-free notice is handed to a ready body
- **THEN** it identifies CCCC Mail and its selected binding without advancing the Mail cursor

#### Scenario: A Mail Notice Arrives During Chat Batching

- **WHEN** a Mail notice becomes eligible while a chat notice is coalescing or waiting on readiness
- **THEN** the gateway evaluates the Mail notice under the Mail policy
- **AND** the chat notification watermark, chat unread count, and Mail cursor stay independent

#### Scenario: A Direct Client Pulls Ordinary Chat

- **WHEN** the agent uses direct `houmao-cccc` to pull chat while deferred Mail exists for the same Actor
- **THEN** the direct pull returns only eligible chat and leaves deferred Mail available for a separate explicit Mail read

#### Scenario: The Same Actor Has Pending Chat and Mail

- **WHEN** the Actor lists chat, opens and acknowledges a chat item, then explicitly consumes a Mail batch
- **THEN** only the selected chat item leaves its chat inbox and only the explicit Mail read advances its Mail cursor
- **AND** chat notice reconciliation leaves the ordinary Mail notice policy and offline and online email reminder state intact
