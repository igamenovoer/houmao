# Instructional CCCC Chat Suite

Status: draft

Agent-driven verification for Houmao-managed Web agents collaborating through the optional `houmao-cccc` gateway plugin. The cases cover managed-self discovery, count notices, reads during an active turn, explicit acknowledgment, reply ancestry, and unread messages across gateway reattachment. The graded flows use CCCC chat for all peer communication.

## Baseline Preconditions & Isolation

- Realwork checkout: Houmao repository root on `devel` (`$REPO_ROOT`, resolved through `git rev-parse --show-toplevel`).
- **Manager and plugin.** Use matching builds of `houmao-mgr` and `houmao-cccc` with the managed inbox notice presentation and receiver v2 support. Set `HOUMAO_MGR` and `HOUMAO_CCCC` to those two executables. The default is the workspace Pixi environment at `$REPO_ROOT/.pixi/envs/default/bin/`.
- Model pool: select a Web-capable key with `HOUMAO_TEST_MODEL` for both agents. Set `HOUMAO_TEST_MODEL_A` or `HOUMAO_TEST_MODEL_B` to override either slot. Store client executables and reasoning presets in the selected entries. [Model pool setup](../../fixtures/agent-launch/README.md)
- **CCCC service.** Set `CCCC_ENDPOINT` to an already-running external-receiver protocol 2 service built from the tracked pin and patches. [Native build and service tooling](../../../tools/cccc/README.md)
- Shared-service boundary: the suite creates one uniquely named Group and two inert external-receiver Actors. It never starts, stops, resets, or reconfigures the selected CCCC service and never touches another Group or grant.
- Local service identity: select a runtime descriptor and binary built from the complete tracked receiver patch series, including `0005-managed-chat-inbox-notices.patch`. Configuration verifies PID, executable, build receipt, protocol 2, patch series, and binary hash. For a separately administered service, use its configured endpoint and negotiated managed inbox capability.
- Private external root: Houmao rejects plugin credential files inside the checkout. Set `CCCC_PRIVATE_ROOT` to an owner-private directory outside `$REPO_ROOT`, defaulting to `$HOME/.local/state/houmao/cccc-instructional`. The helper creates one run-specific subdirectory, uses the supported grant exporter, and deletes only the two run-owned credential documents during cleanup.
- Project-local temporary root: `$REPO_ROOT/tmp/instructional-tests/<run-id>/`. Temporary scripts, fixture homes, plugin selections without tokens, and evidence remain under this Git-ignored directory. The external credential directory is a product-required exception and contains no evidence.
- Isolation: each fixture prepares with `--tmux-server new` and owns a private tmux socket, registry, runtime root, home, gateway port, and native Web origin. The two agents have distinct Houmao UUIDs and CCCC Actor registrations. Never touch the caller's default tmux server or an agent this run did not create.
- Operator recovery channel: `configure` joins each agent to its run-local offline filesystem mailbox. `recovery-post` is available only for operator-originated recovery after a failure; it requires an explicit confirmation flag and invalidates the graded flow. It is not a peer backup channel and cannot turn a CCCC failure into a pass.
- Concurrency: parallel runs need distinct run IDs and fixture roots. The unique Group isolates CCCC state on a shared service. Do not double-drive one agent or reuse a run handle.

## Launch

Select the workspace manager and plugin so both match the checkout under test. `pixi install` is sufficient; no separate uv tool install is used:

```bash
pixi install
```

Create the private run workspace and verify the live preconditions:

```bash
umask 077
unset TMUX TMUX_PANE TMUX_TMPDIR
export REPO_ROOT="${REPO_ROOT:-$(git rev-parse --show-toplevel)}"
export BUNDLE_ROOT="$REPO_ROOT/tests/instructional/agent-cccc"
export RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-agent-cccc"
export RUN_TMP="$REPO_ROOT/tmp/instructional-tests/$RUN_ID"
export EVIDENCE="$RUN_TMP/evidence/agent-cccc"
export RUN_META="$RUN_TMP/run-meta.json"
export HOUMAO_MGR="${HOUMAO_MGR:-$REPO_ROOT/.pixi/envs/default/bin/houmao-mgr}"
export HOUMAO_CCCC="${HOUMAO_CCCC:-$REPO_ROOT/.pixi/envs/default/bin/houmao-cccc}"
export CCCC_ENDPOINT="${CCCC_ENDPOINT:?Set the receiver v2 service endpoint}"
export CCCC_SERVICE_RUNTIME="${CCCC_SERVICE_RUNTIME:?Select the managed inbox receiver runtime.json}"
export CCCC_PROVIDER_BINARY="${CCCC_PROVIDER_BINARY:?Select the matched receiver binary}"
export CCCC_PRIVATE_ROOT="${CCCC_PRIVATE_ROOT:-$HOME/.local/state/houmao/cccc-instructional}"
mkdir -p "$RUN_TMP/scripts" "$RUN_TMP/runtime/runs-a" "$RUN_TMP/runtime/runs-b" "$EVIDENCE"
git check-ignore -q "$RUN_TMP" || { echo "RUN_TMP is not Git-ignored" >&2; exit 1; }
chmod 700 "$RUN_TMP"
test -x "$HOUMAO_MGR" && test -x "$HOUMAO_CCCC"
test ! -e "$CCCC_PRIVATE_ROOT" || test -d "$CCCC_PRIVATE_ROOT"
for slot in a b; do
  pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" check \
    --pool-slot "$slot" --mode web --surface manager --live \
    > "$EVIDENCE/$slot-check.json" || exit 1
done
curl -fsS "$CCCC_ENDPOINT/api/v1/health" >/dev/null
"$HOUMAO_MGR" --version
"$HOUMAO_CCCC" --version > "$EVIDENCE/cccc-version.txt"
"$HOUMAO_CCCC" --help >/dev/null
```

Prepare two managed Web agents with the general CCCC correspondent role.

```bash
pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" prepare \
  --pool-slot a --mode web --surface manager \
  --prompt-mode unattended --tmux-server new \
  --role cccc-a --system-prompt-file "$BUNDLE_ROOT/helpers/roles/cccc-correspondent.md" \
  --run-root "$RUN_TMP/runtime/runs-a" > "$EVIDENCE/a-prepare.json"
export RUN_A="$(jq -r '.run_dir' "$EVIDENCE/a-prepare.json")"

pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" prepare \
  --pool-slot b --mode web --surface manager \
  --prompt-mode unattended --tmux-server new \
  --role cccc-b --system-prompt-file "$BUNDLE_ROOT/helpers/roles/cccc-correspondent.md" \
  --run-root "$RUN_TMP/runtime/runs-b" > "$EVIDENCE/b-prepare.json"
export RUN_B="$(jq -r '.run_dir' "$EVIDENCE/b-prepare.json")"
test -f "$RUN_A/run.json" && test -f "$RUN_B/run.json"
```

Launch both agents and seed one ordinary native conversation in each before attaching CCCC. The work file supports the first scenario and is not a communication channel:

```bash
pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" \
  launch --run-dir "$RUN_A" > "$EVIDENCE/a-launch.json"
pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" \
  launch --run-dir "$RUN_B" > "$EVIDENCE/b-launch.json"
printf 'cobalt\n' > "$RUN_A/workdir/shared-note.txt"
printf 'cobalt\n' > "$RUN_B/workdir/shared-note.txt"
pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" prompt \
  --run-dir "$RUN_A" --prompt "Remember the phrase amber desk and reply with the single word ready." \
  > "$EVIDENCE/a-seed.json"
pixi run python "$REPO_ROOT/scripts/agents/test-fixtures/fixture.py" prompt \
  --run-dir "$RUN_B" --prompt "Remember the phrase silver lamp and reply with the single word ready." \
  > "$EVIDENCE/b-seed.json"
```

Provision the Group and grants, join the operator-only recovery mailboxes, and attach both plugins. Credential contents never enter the run metadata or agent briefs:

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" configure \
  --run-a "$RUN_A" --run-b "$RUN_B" --endpoint "$CCCC_ENDPOINT" \
  --service-runtime "$CCCC_SERVICE_RUNTIME" --provider-binary "$CCCC_PROVIDER_BINARY" \
  --private-root "$CCCC_PRIVATE_ROOT" --run-meta "$RUN_META" \
  --evidence-root "$EVIDENCE" > "$EVIDENCE/configure.json"
```

## Doctor

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" doctor \
  --run-meta "$RUN_META" | tee "$EVIDENCE/doctor.json"
```

Doctor exits zero only when the selected service identity remains valid, both gateways and native bodies are healthy, both CCCC bindings are connected to the recorded owner/Group/Actor with stable binding IDs, native PID/supervisor/conversation identities match the pre-attachment snapshots, and both operator-only offline recovery mailboxes remain registered. Run Doctor before the first scenario, on each fresh run, and after every failed or surprising drive.

## Drive

Each case uses a fresh neutral token, a case-specific evidence directory, and an explicit effective delivery policy:

```bash
export TOKEN="desk-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
export CASE_SLUG=two-agent-chat-round-trip
export CASE_EVIDENCE="$EVIDENCE/$CASE_SLUG"
mkdir -p "$CASE_EVIDENCE"
```

Use `prompt` for ordinary operator requests. Agents choose and execute their own local `houmao-cccc` commands or matching local plugin HTTP routes in the round-trip smoke. The burst helper supplies deterministic traffic from separately provisioned synthetic Actor registrations. `cccc` exposes read-only inspection. `delivery` sets and waits for the effective pull, ASAP, or batch policy. `audit` rejects peer mail and provider administration in agent calls.

Run each active case with a fresh Group. The round trip checks guided read, acknowledgment, and exact reply ancestry. The busy-turn burst checks a bounded prompt, an independent in-turn read, and an explicit acknowledgment that leaves the older unread entries available.

## Evidence

Save artifacts under `$RUN_TMP/evidence/agent-cccc/<scenario-slug>/`. Collect the effective delivery policy, native notice text, selected native tool results, and authoritative provider or gateway state. A count notice can establish a native wake-up. The tool result establishes retrieval, and the explicit receipt establishes acknowledgment.

| Artifact | Required evidence |
| --- | --- |
| `configure.json` / `run-meta.json` | Run-owned Group, owner/Actor/binding identities, gateway coordinates, grant IDs without tokens, and body-preservation snapshots. |
| `cccc-version.txt` | Installed `houmao-cccc --version` output for the selected matching CLI. |
| `doctor*.json` | Compatible provider identity, healthy agents, connected bindings, stable native bodies, and operator recovery mailbox registrations. |
| `delivery.json` | Active effective pull, ASAP, or timed-batch policy and its revision. |
| `round-trip.json` | Exact inbox event, selected read, acknowledgment, and threaded agent-authored reply. |
| `notice.json` | The native count and guide with a bounded byte length. |
| `sent.json` / `in-turn.json` | Stored burst event identities, bounded body reconstruction, and exact acknowledgment during active work. |
| `a-transcript-*.jsonl`, `b-transcript-*.jsonl` | Actual local send, listing, reading, acknowledging, and replying. |
| `channel-audit.json` | Actual bash tool calls and zero Houmao mail, CCCC Mail, or provider-admin fallback. |
| `stop.json` | Owned-agent and private-tmux cleanup, grant revocation, verified Group absence, credential deletion, and surviving evidence root. |

A pass requires agreement among native prompts, tool results, gateway receipts, and CCCC history. Cleanup must preserve `evidence/`.

## Cleanup

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" stop \
  --run-meta "$RUN_META" | tee "$EVIDENCE/stop.json"
find "$EVIDENCE" -type f | sort > "$EVIDENCE/evidence-check.txt"
```

`stop` disconnects the two receivers where possible, stops only the recorded agents and verified private tmux servers, revokes only the two recorded grants, deletes only the recorded Group, verifies its absence, deletes the two external credential documents, and leaves evidence untouched. It is safe to retry after a partial cleanup; do not replace it with process-name kills or shared-service lifecycle commands.

If an agent is wedged and an operator recovery note is necessary, first capture the failed CCCC evidence and classify the scenario as failed or blocked. Only then use the explicitly confirmed offline operator path:

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" recovery-post \
  --run-meta "$RUN_META" --role b --confirm-operator-recovery \
  --subject "Operator recovery" --body "Stop the current work and become ready for shutdown."
```

This command never represents peer communication and cannot contribute to a passing scenario.

## Helpers

| Helper | Invocation | Purpose |
| --- | --- | --- |
| `helpers/cccc_lab.py` | `pixi run python tests/instructional/agent-cccc/helpers/cccc_lab.py --help` | Provision, attach, inspect, and clean up the managed agents and their CCCC Group. |
| `helpers/verify_inbox_burst.py` | `pixi run python tests/instructional/agent-cccc/helpers/verify_inbox_burst.py --help` | Verify the busy receiver’s explicit bounded reads and count notice against twelve synthetic senders. |
| `helpers/roles/cccc-correspondent.md` | `fixture.py prepare --system-prompt-file tests/instructional/agent-cccc/helpers/roles/cccc-correspondent.md` | General worker and CCCC correspondent role; forbids all peer-mail channels and provider administration. |

`cccc_lab.py` defaults to `$HOUMAO_MGR` and `$HOUMAO_CCCC`, then the workspace Pixi tool paths. Run any subcommand with `--help` for its exact inputs. Error output excludes credential contents and provider response bodies.

## Case Index

| Case | Capability tags | User-visible behavior |
| --- | --- | --- |
| [two-agent-chat-round-trip.md](cases/two-agent-chat-round-trip.md) | `multi-agent`, `dsh-web`, `cccc-chat`, `peer-discovery` | Two real agents discover one another, perform file-reading work, and complete a threaded CCCC `request_reply` exchange without mail. |
| [Read Chat During a Busy Turn](cases/gateway-queue-wait-and-read.md) | `web`, `cccc-chat`, `inbox`, `push`, `batching` | An active recipient reads independently of notice timing, acknowledges a later event, and then receives one bounded notice. |
| [Read Chat After Reattachment](cases/gateway-reconnect-pending-delivery.md) | `multi-agent`, `web`, `cccc-chat`, `gateway-recovery` | The managed recipient keeps its binding and reads pending chat after reattaching its gateway. |

## Inbox Burst Self-Proof

The 2026-11-29 UTC run used Kimi Web with `Qwen/Qwen3.8-27B-FP8` and the actual CCCC receiver with the managed inbox patch. Twelve distinct Actor registrations stored requests while the recipient ran one shell tool. The agent acknowledged the latest request and reconstructed the oldest 15,150-byte body from thirteen detail pages within its 2,048-byte response budget. After the agent yielded, its native journal showed one 338-byte notice for eleven unread messages. The unread count remained eleven after the notice and its quiet period. [Burst evidence](../../../tmp/instructional-tests/20261129T160310Z-cccc-burst-axXSrL/evidence/agent-cccc/gateway-queue-wait-and-read/)

## Historical Receiver v2 Self-Proof

On 2026-11-25, the revised five-case suite passed against commit `555e4f2d693c95fcd7046baa7779e63e3ac009e8` with the test-bundle revisions in the working tree. Two real fixture-managed DSH Web `0.2.2-rc.3` agents used self-hosted `Qwen/Qwen3.8-27B-FP8` with `xhigh` reasoning and workspace builds of `houmao-mgr 3.0.0rc8` and `houmao-cccc 0.3.0`. The isolated receiver v2 service at `127.0.0.1:18852` used all four tracked provider patches at upstream revision `d12732ebd6dfdbc260a59a286bd5e510d04d4832`; its verified binary SHA-256 was `a55d121555b794130ffd2065c97d8612cbc3637d721646e5716ddb69b924d71e`.

- Pull round trip request `ffc7e0d823c147b9a51273e392e4f0c2` used native request handle `msg_cccc.CQ58yOedNe9tyIMf`, recorded one accepted attempt `ccded319-4240-4901-8c5d-2713f178172c`, and received reply `7328f32a5f574bbc8b6923e29e3fcf70` with text `cobalt desk-eb5785` and exact parent ancestry. Both agents inspected the handoff with `chat deliveries --handle`, their receipts matched the independent lookup, and both used `members --group`.
- Timed push batch produced one native message `7eba3374-784b-4c4a-8c6c-00dee5a749ac` with one request fence, two distinct handles, original CCCC order, timestamps, and sender. Requests `3550587187a440e284c9a14b16ee3155` and `fa3413adafa148d580e9adb7763a0d11` each had one accepted attempt and one exact-parent reply.
- Busy ASAP recorded zero token occurrences in B's native transcript during a real shell turn. After readiness, request `3fd545d909c4483995fc3469f0678d5f` had one accepted handoff and reply `ca8c5b4fcd5b4514961d4c1dd1a96715`.
- Queue access completed both the yielded ordinary notification and the in-turn queue path. The two staged replies produced `gateway_tool_read` attempts `b436b9fc-00e9-48d6-bb71-0bcb4e5461c6` and `bcd096b8-4705-4883-a0bd-88a16bbb9cf2`, exact confirmations `d7453a098f0644e99df0d20bc6355826` and `49184c33f0ec43008559ea4ea76f5add`, and the follow-up moved from `offered` to `accepted` on attempt `8ab6958e-9fba-44f9-8bed-5ed63cb2db63`.
- Reconnect preserved the native body and Actor binding. Attempt `623c432c-9a4f-4d8e-ad54-1032ded9b2f9` for event `785a6f5af1b9499196e032daa129f33d` moved from `pending` to `accepted`, with fresh handle `msg_cccc.vTSyJBwqvhe3SOGH` and reply `7c71dfd930b04ed69a2e6631537c11d8`.
- All five channel audits passed. Cleanup stopped both agents and private tmux servers, revoked both grants, deleted and verified absence of the run Group, removed both external credential files, and retained all 121 evidence files.

Private evidence is under `tmp/instructional-tests/20261125T140656Z-agent-cccc-v2-queue/evidence/agent-cccc/`. Each scenario keeps its native request fence, receipt identity, reply and delivery proofs, both transcripts, CCCC history, and channel audit. The four-patch receiver service used for this run was stopped after cleanup; the persistent v1 services on ports 8848 and 8849 were not touched.

## Historical Receiver v1 Self-Proof

All three cases passed on 2026-11-25 with `houmao-mgr 3.0.0rc7`, `houmao-cccc 0.2.0`, DSH `0.2.2-rc.3`, and self-hosted `Qwen/Qwen3.8-27B-FP8` at commit `e20dc9b882f611575e2199ef89fade36e93f8a51`. The real patched CCCC protocol-1 service at `127.0.0.1:8849` matched its managed build receipt; no agents, model, provider transport, or delivery receipts were mocked.

- `two-agent-chat-round-trip`: request `2e45a2bd6ad1443b9083f08e757625a6` had one `accepted` handoff. B's native read tool returned `cobalt`, and its threaded native `send` reply `aaed2d646c944123beaae34de437be80` contained the file word and marker. The channel audit found no peer mail or provider administration.
- `busy-refusal-and-explicit-retry`: B's real `sleep 45` turn produced initial `refused`. B's transcript had no request token after it became ready. A used `chat retry`, producing chronological `refused,accepted` attempts and threaded reply `f81a11a114fa46b4a1d8749988e47c0e` on the original request.
- `gateway-reconnect-no-replay`: B's gateway detach produced initial `failed`. Reattachment preserved the binding ID, native PID, supervisor identity, and native session. B had no request token before A's explicit retry; final attempts were `failed,accepted` with threaded reply `e7895ebe386c488d89056fb0b8230a84`.
- Cleanup stopped both agents and private tmux servers, revoked both grants, deleted and verified absence of Group `g_2e3c096c7ffb`, and removed both external Actor credential files. A repeated stop returned the same clean result with both agents and sockets already absent. All 63 evidence files present at cleanup survived.

Evidence is under `tmp/instructional-tests/20261125T061701Z-agent-cccc/evidence/agent-cccc/`; each case has `round-trip.json`, `final-recheck.json`, native history/deliveries, both transcripts, and `channel-audit.json`. The durable report is `.imsight-arts/project-mgr/agent-driven-testing/reports/20261125T062600Z-agent-cccc.md`.

Three harness gaps were corrected and re-verified: initialize the run-local offline store before mailbox registration, read DSH Web's nested liveness/readiness state instead of headless-only fields, and compare CCCC's newest-first receipts in chronological order. The role was also aligned with the product's supported local plugin HTTP alternative to the CLI. A separate first setup attempt under `tmp/instructional-tests/20261125T061546Z-agent-cccc/` was cleaned without running a scenario. No product regression was observed.

The operator-only filesystem recovery channel was registered but not invoked. Other clients/models, remote CCCC deployments, provider crash/restart, CCCC Mail, and all agent-to-agent mail remain outside this suite's verified scope.
