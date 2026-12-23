# Launch Dossiers

Use this subskill when the user explicitly wants native launch dossiers, recipe-backed native launch defaults, or the exact `internals native-agent launch-dossiers ...` surface.

Launch dossiers are low-level native-agent launch material. The maintained CLI surface is `houmao-mgr internals native-agent launch-dossiers ...`.

## Preconditions

- Read [../../references/common/launcher.md](../../references/common/launcher.md).
- Read [../../references/common/missing-inputs.md](../../references/common/missing-inputs.md).
- Read [../../references/common/profile-lanes.md](../../references/common/profile-lanes.md).
- Read [../../references/common/credential-routing.md](../../references/common/credential-routing.md) when auth overrides are involved.
- Confirm the user explicitly wants provider-aligned native launch material rather than an ordinary project profile.

## Workflow

1. Determine the action: `list`, `get`, `add`, `set`, `replace`, or `remove`.
2. Recover required launch-dossier inputs from the prompt and explicit recent context.
3. Ask for any missing required inputs before running a command.
4. Use the chosen `houmao-mgr` launcher.
5. Run the matching launch-dossier command.
6. Report the returned launch-dossier data and any defaults that affect later launch.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shapes

```text
<chosen houmao-mgr launcher> internals native-agent launch-dossiers list
<chosen houmao-mgr launcher> internals native-agent launch-dossiers get --name <name>
<chosen houmao-mgr launcher> internals native-agent launch-dossiers remove --name <name>
```

For `add`, same-name replacement, and launch-dossier config-document preparation, use the CLI-owned config draft before running the maintained command:

```text
<chosen houmao-mgr launcher> internals config-drafts generate --id internals.native-agent.launch-dossier --intent '{"fields":{"name":"reviewer-native","recipe":"reviewer-codex","credential":"reviewer-creds"}}'
```

The `internals.native-agent.launch-dossier` config draft is intentionally minimal. Its JSON intent must contain a top-level `fields` object whose only draft fields are `name`, `recipe`, and `credential`. For model, env, mailbox, launch posture, managed header, prompt overlay, notifier appendix, memo seed, restart chat-session policy, or other stored defaults, use the maintained `internals native-agent launch-dossiers add|set` fields directly instead of adding them to the draft intent.

## Add And Set Fields

- `--agent-name`
- `--agent-id`
- `--workdir`
- `--auth`
- `--model`
- `--reasoning-level`
- `--prompt-mode unattended|as_is`
- repeatable `--env-set NAME=value`
- run mode: `--mode headless|service|tui|web` at `defaults.posture.mode`
- layered per-tool parameters: `--tool-params JSON-OR-@PATH` (`tool_params.permissions`)
- gateway posture: `--no-gateway`, `--gateway-port`
- restart chat-session policy and managed-header defaults (`MANAGED_PROMPT_HEADER_VERSION = 2`) where supported on `set`

## Set Clear Fields

- `--clear-auth`
- `--clear-workdir`
- `--clear-model`
- `--clear-reasoning-level`
- `--clear-prompt-mode`
- `--clear-mode`
- `--clear-tool-params`

## Notes

- The skill subcommand is `launch-dossiers`; the CLI command family is `internals native-agent launch-dossiers ...`.
- `launch-dossiers set` patches without dropping unspecified defaults.
- `launch-dossiers add --yes` is only for intended same-name replacement; omitted optional fields are cleared.
- For covered launch-dossier config documents, treat `internals config-drafts generate` output as authoritative for source kind, required credential/auth reference, and YAML shape.
- `--auth` and `--clear-auth` change the launch-dossier auth override by display name; they do not mutate credential bundle contents.

- Store `--mode` only when the operator requests a supported mode. Use `--clear-mode` to return to the [tool default](../../references/common/profile-lanes.md#qualified-run-modes). Choose prompt policy independently.

## Guardrails

- DO NOT route `project profile ...` through this subskill.
- DO NOT route loosely stated profile requests here; use `profiles` unless the user explicitly asks for native launch dossiers.
- DO NOT remove and recreate a launch dossier for ordinary edits.
- DO NOT treat launch-dossier `--auth` changes as credential CRUD.
- DO NOT route low-level recipe editing through this subskill.
- DO NOT invent launch-dossier names, recipe names, or field overrides.
