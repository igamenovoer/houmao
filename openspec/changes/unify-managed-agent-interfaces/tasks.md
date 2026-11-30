# Tasks

## 1. Define and Discover Managed Operations

- [ ] 1.1 Extend the core operation definitions and the public plugin SDK with typed command metadata, target, effects, return class, help and recovery. Bind each declared effect to the actual handler and permission selector. Validate duplicate IDs, command paths, route conflicts and missing mappings at registration.
- [ ] 1.2 Add static installed-command discovery and offline nested help. Verify real `houmao-mgr` invocations from an empty directory, with no registry, gateway, plugin credentials or selected peer. Test core-only and independently installed core plus CCCC wheels.
- [ ] 1.3 Implement policy-protected `GET /v1/capabilities` and `agents self capabilities` with bounded pages. Test one, two and zero visible instances, an incompatible wheel, a disconnected provider, stale generation, and a caller restricted to one instance. Verify that observing capabilities never activates a plugin or submits work.
- [ ] 1.4 Publish the manager’s offline starting point and the live capability response alongside the SDK and packaged manual. Check the maintained state, usage, files, memory and reminders inventory as well as messaging. Run examples against the installed parser, compare routes and permissions, and verify self-state help for detached Hermes.

## 2. Cut Over the Core CLI and Gateway Routes

- [ ] 2.1 Move attributed peer work and public notices to their typed operations. Update the current manager, gateway client and passive adapters together. Verify quoted task text, verified source identity, the detached authority’s immediate result, and refusal of direct-control fields under requester-only permission.
- [ ] 2.2 Expose scoped `control prompt` and `control interrupt` with the applicable immediate and queued policies. Wire saved headless turn references to the existing inspection commands. Test TUI, headless and service/Web admission, explicit policy and execution overrides, native pending versus durable queue, and retired duplicate submissions with zero dispatch.
- [ ] 2.3 Move ordinary CLI email to `email`; expose the protected email status, messages GET and typed lifecycle routes. Move the list binding precondition and filters into the signed query. Verify offline and online pagination, cursor/binding conflicts, reply receipts, owner-file policy, notifier rounds and passive forwarding before retiring old paths.
- [ ] 2.4 Place raw signed HTTP under the explicit integration client. Verify that a pasted plugin URL gives the expected base form, legitimate HTTPS proxy prefixes survive exactly once, and a failed signed request never retries unsigned, through a passive route, or as public input.
- [ ] 2.5 Update the CLI reference and gateway/mail manuals with the core cutover table. Exercise examples against the installed CLI and HTTP schemas, including one-correction recovery from `unread_only` for both clients.

## 3. Expose CCCC Through the Optional Package

- [ ] 3.1 Register managed `chat` and `cccc-mail` with the optional wheel. Put every ordinary chat route under the selected instance’s `/chat` namespace. Verify help, member IDs, instance ambiguity, implicit handle selection, direct-only pull, and receipt-only results for writes and markers.
- [ ] 3.2 Adapt the new send/reply inputs to the existing qualified receiver. Resolve the Actor and connection fence privately and map `--request-reply` to native `request_reply`. Test an ordinary send, mixed/unsupported recipients, a stale fence, nondefault instance and a linked reply to a broadcast’s original author.
- [ ] 3.3 Map explicit read and processed markers, progress, investigator trace and deliberate redelivery to their existing permissions and evidence. Test silent idempotent marks, sender/recipient row visibility, unsupported presentation evidence and a historic registration after replacement.
- [ ] 3.4 Expose deferred Mail consume, cursor inspection, receipt lookup and non-consuming deferred history under its own family. Test ordered batches, bounded read budgets, lost-response reconciliation and isolation from ordinary email and chat. Keep direct-profile round trips behind explicit selection.
- [ ] 3.5 Update the CCCC package guide, installation example and gateway reference. Verify separate wheel help, a managed command through a named instance, explicit direct use, and non-executing guidance from every retired ordinary chat command or URL.

## 4. Bound Context and Preserve Explicit Full Reads

- [ ] 4.1 Implement the authorized preview projection and scoped cache. Verify exact 0/49/50/51-code-point and longer vectors, emoji, combining forms, CRLF, whitespace, repeated prefixes and distinct handles sharing a checksum. Independently recompute MD5 over every complete original UTF-8 input.
- [ ] 4.2 Produce bounded, ordered inbox and history pages from retained events, including cold cache, concurrent writes/ACKs, filtered deferred Mail and unenumerable provider gaps. Test current authorization on cache hits, named instance isolation, finite fill work, and absence of invented hashes, missing rows or fabricated empty counts.
- [ ] 4.3 Implement the explicit text-body gateway/client transport and exact-output manager leaf. Test plain stdout, redirection, fancy and JSON modes, long escaped text across private page boundaries, interruption, changed scope, repeated cursors and mid-read failure with empty CLI stdout.
- [ ] 4.4 Apply status-only projection at the actual HTTP and CLI response boundaries and adjust model-input evidence for the new command shape. Put a marker after code point 50. Verify only get-body exposes it across ordinary agent-facing surfaces, including nested mutation responses, error output and notices. Verify private retrieval, shell redirection and a preview alone never establish model presentation.
- [ ] 4.5 Document the three return classes, checksum input, and a shell-redirection example. Run the documented operations against a real retained message and compare output bytes and checksums without persisting its private text in the published report.

## 5. Reconcile Writes and Give Actionable Feedback

- [ ] 5.1 Persist each client send/reply operation ID before first I/O and record a fenced operation at the gateway before calling the provider. Enforce caller/binding/generation and canonical input fingerprints. Test simultaneous requests, identical intentional sends, conflicting reuse, rotated signers and restarts.
- [ ] 5.2 Implement read-only operation reconciliation, including bounded recovery from authoritative provider evidence. Inject loss immediately before dispatch, after provider commit and before finalizing the local trace. Verify positive matches, unknown outcomes, stale registration and forbidden lookups, counting native events before and after reconciliation.
- [ ] 5.3 Generate safe CLI and HTTP diagnostics from the operation definitions. Replay the recorded wrong send mode, misplaced group/token flags, direct-only pull, unknown Actor, stale handle, wrong URL, invalid unread filter and missing selector. Verify the next advised action, correct stream/exit or HTTP status, and zero private inputs or unintended writes.
- [ ] 5.4 Document error examples and operation reconciliation in the manual. Run the copyable commands under the original authority and verify that a lost response never suggests creating another send.

## 6. Align Agent Instructions and Qualify Discovery

- [ ] 6.1 Render count-only notices from the actual command definitions. Migrate agent, operator and email subskills, prompts, docs and first-party consumers. Check singular/plural grammar, two installed instances, 1,024 UTF-8 bytes or the smaller host limit, offline help, and absence of bodies, per-message metadata and retired executable guidance.
- [ ] 6.2 Extend the instructional bundle with a discovery variant and a separately scored communication, usability and CUDA report. Inspect the rendered fixture prompts, briefs and starting workspaces for prewritten command recipes or supplied recipient lists. Verify that the observer can identify the source and outcome of a peer’s command without coaching.
- [ ] 6.3 Run installed Chat/Mail and actual receiver qualification, including both managed gateway process modes, direct-profile access and the 100-Actor broadcast. Verify 99 silent read/progress updates, the one original plus one substantive reply, and scoped native reply ancestry with zero extra prompts from status traffic.
- [ ] 6.4 Run four parallel Qwen 3.8 peers in a new retained CCCC Group. Use advisory private workspaces, distinct technical preferences, the existing task and research resources, no assigned roles, free discussion and no test-imposed token cap. Verify 12 introductions and 12 requested conversational acknowledgments before the 20-minute optimization window. Record uncoached discovery, observed recovery, recipient progress, independent CUDA validation and post-run UI access. Preserve earlier Groups.
- [ ] 6.5 Run formatting, lint, typecheck, unit tests, the affected integration suites, distribution checks and strict OpenSpec validation. Compare packaged help and route inventories with the design’s cutover map. Verify that historical evidence is preserved and core-only installs remain usable.
