# Spec Delta

## ADDED Requirements

### Requirement: Harnesses Own Chat Signing and Verification

The gateway and supported manager clients SHALL handle required request signing and verification using the already selected caller, target, generation, and operation. Admitted managed sends, replies, explicit ACKs and processing reports SHALL have signed harness provenance. Ordinary callers SHALL supply their intended operation and message fields. Caller-supplied claims about the signer, verification result, or Actor identity SHALL grant no authority.

#### Scenario: A Manager Submits a Chat Operation to a Protected Gateway

- **WHEN** an enrolled manager client submits a supported chat mutation using its selected signer, or the managed-self CLI sends one through its verified gateway
- **THEN** the respective client constructs the request proof, ingress verifies it and authorizes the exact action, and the gateway records signed provenance for the admitted operation
- **AND** the agent can choose a message handle, text, and reply operation ID without constructing, reading, or forwarding any signature

#### Scenario: An Open Local Policy Admits a Request

- **WHEN** policy permits an unsigned caller to perform an operation
- **THEN** provenance identifies the gateway as the attesting harness and the admitted caller as anonymous, preserving the actual policy decision

#### Scenario: Caller Proof Fails or the Selected Signer Is Missing

- **WHEN** an operation requires a proof that the client cannot produce or ingress cannot validate
- **THEN** the operation fails before its effect, with safe recovery guidance
- **AND** a message signature from an earlier operation cannot satisfy that request or change the selected caller

### Requirement: Restricted Message Traces Preserve Verifiable Provenance

The harness SHALL retain a versioned, signed record tied to the native event and operation outcome. A reply SHALL identify its parent. An ACK or progress observation SHALL identify its concrete recipient registration and the source of the evidence. The record SHALL identify the attesting key and support later verification after key rotation. Access to the signature SHALL require explicit inspection under current target-scoped authority.

#### Scenario: An Investigator Traces a Reply and Its Acknowledgment

- **WHEN** an authorized investigator requests the trace for a retained event
- **THEN** they can verify the signature over the selected message or ACK metadata and its content digest where applicable, and distinguish the originating binding, verified caller or anonymous admission, parent, and recipient-specific outcome
- **AND** inspection returns neither private keys, provider credentials, live caller proofs, raw headers, nor replayable challenges

#### Scenario: A Reader Has Ordinary Chat Permission

- **WHEN** the reader lists messages, opens details, replies, handles an error, or queries public status
- **THEN** ordinary results expose no raw signature, and the reader’s access to the event alone does not authorize restricted trace inspection

#### Scenario: A Retried Operation Has Incomplete or Historical Evidence

- **WHEN** a response is lost, a signing key rotates, an old unsigned event is selected, or trace finalization was interrupted
- **THEN** inspection distinguishes verified, pending, failed verification, and historical evidence unavailable as applicable
- **AND** retrying or repairing evidence cannot append a duplicate message or advance acknowledgment twice

### Requirement: Recipient Progress Has Scoped Readers and Trusted Writers

The managed gateway SHALL permit a sender to inspect progress for the original addressed registrations and a recipient to inspect its own row. Wider inspection SHALL require its own authority. The adapter SHALL accept observations only from authorized Houmao bindings and derive the Group, original event, recipient, generation and evidence source from validated context. Local daemon IPC and its caller-provided `by` hint SHALL stay inside the operator trust boundary.

#### Scenario: The Sender Inspects One of Its Recipients

- **WHEN** A looks up B on A’s Send, B looks up its own row, or an operator uses explicit inspection authority
- **THEN** the caller can see the permitted native fields, vendor milestones and evidence kinds without obtaining private trace evidence or another Actor’s backlog
- **AND** ordinary history visibility alone cannot enumerate other recipients’ detailed progress or authorize signed trace access

#### Scenario: A Caller Tries to Report Handling for Another Actor

- **WHEN** a caller with an observer handle, anonymous admission, the wrong registration, or a caller-selected evidence kind invokes the processing-report operation
- **THEN** the gateway rejects the assertion before recording progress for the purported peer
- **AND** the verified recipient can report its own handling as `agent_reported`, while only a trusted harness can attest `harness_observed` evidence

#### Scenario: A Remote Gateway Records or Recovers an Observation

- **WHEN** it submits an authenticated, registration-scoped observation to the trusted adapter at the daemon
- **THEN** the adapter validates the original recipient and publishes only the bounded vendor metadata, keeping private attestations, raw tool results, and credential material outside group-visible events
- **AND** a matching `by` string alone cannot establish trusted provenance, and agents receive no general-purpose daemon IPC capability
