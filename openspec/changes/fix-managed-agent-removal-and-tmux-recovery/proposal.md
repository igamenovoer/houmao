# Proposal

## Why

[Issue #110](https://github.com/igamenovoer/houmao/issues/110) reports that Houmao 3.3.1 can delete a Web agent’s manifest while leaving it marked as restartable, or strand a managed agent after tmux disappears. Six Kimi Code trials reproduced the DSH results and exposed a separate Web startup dependency on `DSH_HOME`.

## What Changes

- Make `agents single remove` retire or purge the verified agent even when deleting its session also deletes the manifest. Preserve managed memory and reject changed ownership before deleting anything.
- Let `stop` and `restart` recover from confirmed session loss, including verified exit of a Houmao-managed tmux server. Keep inconclusive probes non-destructive and respect the recorded socket and startup policy.
- Shut down a surviving, verified background gateway before replacing its agent. Keep the original home and logical identity, clean up a failed replacement, and allow a later `start` to retry.
- **BREAKING** Return exit status 1 for unsuccessful action results from `agents single start`, `stop`, and `restart`. Preserve the result on stdout so callers can inspect the failure.
- Launch and restart Kimi Web using its own private home. Keep DSH Web’s native identity and permission checks intact.
- Verify the reported behaviors with isolated tmux servers and real registry writes. Repeat the Kimi Code trials with DeepSeek Flash and no model prompts.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `houmao-mgr-cleanup-cli` covers Web retirement, purge, and reporting of partial removal.
- `agent-discovery-registry` ties removal to the selected generation across session deletion and registry finalization.
- `tmux-integration-runtime` distinguishes verified server exit from an inaccessible terminal.
- `brain-launch-runtime` requires gateway and provider cleanup during broken-session recovery and safe retry on failure.
- `houmao-mgr-agents-scope-cli` defines exit status for selected-agent lifecycle results.
- `kimi-web-control` requires Kimi Web startup independent of DSH configuration.
- `docs-degraded-stale-recovery` describes the supported recovery commands, evidence, and outcomes.

## Impact

The change affects the manager, owner-side lifecycle and registry operations, saved tmux and gateway process evidence, and the shared Web supervisor. Scripts that interpret a zero exit as success will see failures that previously appeared only in the response body. Update the operator reference and regression tests alongside those changes. No new CLI verbs, provider dependencies, or model requests are required.
