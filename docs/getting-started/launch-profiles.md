# Launch Profiles

Launch profiles are reusable, operator-owned, **birth-time** launch configuration. They are distinct from reusable source definitions (specialists, recipes), and distinct from live managed-agent instances. Persisting, listing, inspecting, or removing a launch profile does not by itself create, stop, or mutate a live instance.

For skill-driven authoring, a human operator enters through `$houmao-admin-entrypoint agent-definition profiles ...` for project profiles or the same entrypoint's `launch-dossiers` command for the explicit native lane. The entrypoint delegates to the parent-scoped agent-definition child in its shared sibling; managed agents do not receive that admin-only route.

This page is the conceptual home for the launch-profile model. Other docs link here instead of restating the precedence chain or the easy-versus-explicit lane split inline.

## Why Launch Profiles Exist

A specialist or a recipe answers the question *what is this agent?* — its role prompt, its tool, its skills, its setup, its default credentials. But the same specialist usually needs the same recurring **launch context**: the managed-agent name, the working directory, the credential override for this lane, the mailbox binding, the gateway posture, durable env records, an optional prompt overlay, optional gateway mail-notifier appendix guidance, and sometimes a reusable managed-memory memo seed.

Without a stored launch profile, an operator has to remember and re-type that launch context every time. With one, the launch context becomes a named, persisted, project-local object that both `houmao-mgr` and the system-skill-driven agent surfaces can reference by name.

## Two User-Facing Lanes Over One Shared Model

Houmao keeps the easy-versus-explicit operator split that already exists for source definitions, and surfaces launch profiles through two distinct authoring lanes:

```mermaid
flowchart LR
    subgraph EASY["Easy lane (project ...)"]
        S1["specialist<br/>(easy source)"]
        P1["profile<br/>(easy birth-time)"]
        I1["instance<br/>(runtime)"]
        S1 --> P1 --> I1
        S1 -.->|"direct launch"| I1
    end

    subgraph EXPLICIT["Explicit lane (project agents ...)"]
        S2["recipe<br/>(low-level source)"]
        P2["launch-profile<br/>(low-level birth-time)"]
        I2["managed agent<br/>(runtime)"]
        S2 --> P2 --> I2
        S2 -.->|"direct launch"| I2
    end

    P1 -. shared catalog<br/>launch-profile family .- P2
```

Both lanes write into one shared catalog-backed launch-profile object family, even though the user-facing nouns differ. The split is deliberate:

- **Easy lane** uses the noun `profile`, is specialist-backed, and exposes a smaller, opinionated authoring surface. It is the right place to start when you want reusable defaults without answering every low-level launch question. CLI: `houmao-mgr project profile ...`.
- **Explicit lane** uses the noun `launch-profile`, is recipe-backed, and exposes the fuller low-level launch contract. It is the right place to be when you need precise control over the underlying source recipe and the full launch field set. CLI: `houmao-mgr internals native-agent launch-dossiers ...`.

A specialist-backed project profile and a recipe-backed explicit launch profile are stored as the same kind of catalog object. The difference is the source lane (`specialist` vs `recipe`) and the profile lane (`easy_profile` vs `launch_profile`) recorded on each entry. Both lanes project into the same compatibility tree under `.houmao/agents/launch-profiles/<name>.yaml`.

That shared storage and shared projection path do not make the command families interchangeable. Manage project profiles through `houmao-mgr project profile ...` and native launch dossiers through `houmao-mgr internals native-agent launch-dossiers ...`; wrong-lane management attempts fail with guidance to the correct lane instead of reading, mutating, or deleting the other lane's profile.

## Source Versus Birth-Time Taxonomy

The four operator-authored object families and the two derived runtime objects form one consistent taxonomy:

| Object | Lane | Catalog-stored | Projected to `.houmao/agents/` | Authored by | Notes |
|---|---|---|---|---|---|
| **specialist** | easy | yes | `roles/<name>/`, `presets/<recipe>.yaml`, `tools/<tool>/auth/<bundle-ref>/` | operator (easy) | The reusable easy-lane source definition: role + tool + skills + setup + default auth + durable launch posture. |
| **recipe** | explicit | yes | `presets/<name>.yaml` | operator (explicit) | The reusable low-level source definition. The CLI surface is `internals native-agent recipes ...`; `project agents presets ...` is a compatibility alias for the same files. |
| **project profile** | easy | yes | `launch-profiles/<name>.yaml` | operator (easy) | Specialist-backed reusable birth-time launch configuration. Targets exactly one specialist. |
| **explicit launch profile** | explicit | yes | `launch-profiles/<name>.yaml` | operator (explicit) | Recipe-backed reusable birth-time launch configuration. Targets exactly one recipe. |
| **runtime `LaunchPlan`** | derived | no | no | system | Composed at launch time from the manifest, role, backend, and working directory. Not user-authored. Not persisted as project-local source. |
| **live managed-agent instance** | runtime | no | no | system | The running tmux-backed process plus its registry record, manifest, and gateway state. |

The two profile rows share one underlying catalog model. The CLI surfaces are split for UX reasons, not because the storage is different.

## What Launch Profiles Capture

A launch profile may store, with no inline secrets:

- a source reference (specialist for easy, recipe for explicit),
- managed-agent identity defaults (`--agent-name`, optionally `--agent-id`),
- a default working directory,
- an auth override selected by display name (the actual credentials still live in the auth bundle, while the stored relationship resolves through auth-profile identity),
- an operator prompt-mode override (`unattended` or `as_is`),
- durable non-secret env records,
- secret-free partial `tool_params` for the source tool,
- managed system-skill policy for packaged Houmao-owned skills,
- declarative mailbox configuration (transport, root, address, principal id, and Stalwart-only fields when applicable),
- launch posture defaults (run mode, tmux server, headless pane display, gateway auto-attach, fixed loopback gateway port),
- an optional gateway mail-notifier appendix default,
- a stored restart chat-session policy for future `agents single ... start` (after first start), `agents single ... restart`, and `agents self restart` operations,
- a managed prompt-header whole-header policy (`inherit`, `enabled`, or `disabled`) plus optional per-section policy (`identity`, `memo-cue`, `houmao-runtime-guidance`, `automation-notice`, `task-reminder`, and `mail-ack` set to `enabled` or `disabled`),
- a prompt overlay (mode plus inline text or a referenced file),
- an optional memo seed for managed memory (`houmao-memo.md` and/or contained `pages/`) plus one apply policy.

Inline prompt-overlay text is stored inline. File-referenced overlays are kept as managed file-backed content under the overlay-owned content roots, and the catalog stores only the reference. This keeps long prompt overlays out of the catalog database itself.

## Authoring Tool Parameters

Use `--tool-params <json-or-@path>` on `project profile create|set` or `internals native-agent launch-dossiers add|set`. Project-local recipe-backed profiles also support `project agents launch-profiles add|set`. Houmao validates the mapping against the tool selected by the specialist or recipe.

The `set` command merges the supplied fields with the stored mapping. Use `--clear-tool-params` to restore inheritance from lower layers. A confirmed replacement with `create --yes` or `add --yes` clears tool parameters if the replacement omits them. Inspect the stored mapping with `get --name <profile>`.

Use `--tool-params` on the launch command to override these fields for a single instance. See [Typed Tool Parameters](../reference/build-phase/launch-overrides.md#typed-tool-parameters) for the five layers and migration from older recipe files.

## Choosing a Tmux Server

Save a tmux server choice with `--tmux-server` on `project profile create|set` or `project agents launch-profiles add|set`. At launch, Houmao resolves the saved choice in the execution owner’s context.

| Mode | Server |
| --- | --- |
| `user-default` | Use the execution account’s native tmux default regardless of the enclosing tmux session. Start it if needed. |
| `houmao-default` | Use the owner’s shared Houmao server and start it if needed. |
| `new` | Start a private tmux server for each new agent instance. |
| `socket` | Use the running server at the absolute path supplied with `--tmux-socket-path`. |

```bash
houmao-mgr project profile create \
  --name worker --specialist researcher --tmux-server houmao-default

houmao-mgr project agents launch-profiles set \
  --name nightly --tmux-server socket --tmux-socket-path /run/user/1000/research.sock
```

The matching `get` command and `.houmao/agents/launch-profiles/<name>.yaml` show the saved `defaults.posture.tmux` block. A `set` without tmux flags preserves the block. Setting a new mode replaces the entire block. Use `--clear-tmux-server` on `set` to restore the launch-time fallback.

## Effective-Launch Precedence

When an operator launches from a source plus a launch profile plus direct CLI overrides, the effective launch inputs are composed from five layers in order:

```mermaid
flowchart TD
    A["1. Tool-adapter defaults<br/>(LaunchDefaults)"]
    B["2. Source recipe defaults<br/>(skills, setup, auth, launch.prompt_mode, ...)"]
    C["3. Launch-profile defaults<br/>(project profile or explicit launch profile)"]
    D["4. Direct CLI overrides<br/>(--agent-name, --auth, --workdir, ...)"]
    E["5. Live runtime mutations<br/>(late mailbox registration, etc.)"]

    A --> B --> C --> D --> E
```

Rules:

- Fields omitted by a higher-priority layer survive from the next lower-priority layer.
- Direct CLI overrides win over launch-profile defaults but **never rewrite the stored launch profile**. Overrides such as `--agent-name`, `--agent-id`, `--auth`, and `--workdir` apply to one `create`, `launch`, or `rebuild` and are dropped on the next command from the same profile.
- Home lifecycle stays explicit and separate from process lifecycle: `project agents create` materializes a `stopped` home (`has_started = false`, `native_surface = null`, `stop_reason = "created"`) without starting live processes, `project agents launch` performs fresh birth only (`create` + `start`), and `project agents rebuild --agent-id <id>` re-projects Houmao-managed home files onto a compatible `stopped` home (`stop_reason = "rebuilt"`) while keeping `agent_id`, provider-local history, memory, and session/gateway continuity. None of these mutate the stored launch profile.
- Stored restart chat-session policy is not a birth-time launch default and never applies to first launch or to the initial `agents single ... start` of a freshly `create`d agent (`has_started = false`) unless `--chat-session-mode` is passed explicitly. It is carried as secret-free launch-profile provenance so later `stop` + `start` or `restart` cycles can decide whether the provider should start fresh, ask the provider for its latest chat, or resume an exact provider session ID.
- Live runtime mutations such as late filesystem mailbox registration are runtime-owned. They affect the running session and the runtime manifest, but they never rewrite the stored launch profile.
- For project profiles, the easy lane compiles down through the same five layers — the specialist resolves into a recipe-backed source layer before the launch-profile layer applies.
- Managed system-skill policy resolves as a source/profile pair before the managed home is built. Source specialists and recipes default to the managed `agent` pack; launch profiles default to inheriting the source's effective pack selection.

## Headless Pane Display

Use a specialist-backed project profile to save how Houmao renders live headless events in the managed tmux pane. For an existing specialist named `worker` that supports headless mode, create a profile with `fancy` style and the `detail` level.

```bash
houmao-mgr project profile create \
  --name worker-display \
  --specialist worker \
  --agent-name display-worker \
  --mode headless \
  --headless-display-style fancy \
  --headless-display-detail detail
```

Inspect the saved values with `houmao-mgr --print-json project profile get --name worker-display`. The command output and the profile's YAML projection show the authored values under `defaults.posture`.

```yaml
defaults:
  posture:
    mode: headless
    headless_display_style: fancy
    headless_display_detail: detail
```

Each field resolves independently. A launch flag takes precedence over the corresponding saved value. An unset style defaults to `plain` and an unset detail defaults to `concise`. This launch uses `json` style and the saved `detail` setting.

```bash
houmao-mgr project agents launch --profile worker-display --headless-display-style json
```

Use `project profile set` to update saved values. To remove only the saved detail, run the following command. Future launches from the profile keep the saved `fancy` style and fall back to `concise` detail unless you pass `--headless-display-detail`.

```bash
houmao-mgr project profile set --name worker-display --clear-headless-display-detail
```

Display settings require the resolved run mode to be `headless`. Select it with `--mode headless` or save it in the profile as shown above. Houmao rejects both direct and inherited display settings if the resolved mode is `tui`, `service`, or `web`.

Houmao records the effective style and detail in the instance's runtime manifest and uses those values when the same instance resumes, starts, or restarts. A fresh create, launch, or rebuild resolves them again from the current profile and CLI flags. [Headless Display Options](../reference/cli/houmao-mgr.md#headless-display-options)

## Managed System-Skill Policy

Managed system skills are actor-aware static Houmao instruction packs. The `admin` pack contains welcome, admin entrypoint, shared routines, and both loops. The `agent` pack contains agent entrypoint, shared routines, and both loops. Parent-scoped routines such as `agent-definition`, `agent-messaging`, and `utils-workspace-mgr` live below the standalone shared-routines sibling and cannot be selected as manager pack members.

Source recipes and specialists may store source-owned policy under `launch.system_skills` with modes:

- `default` — use the managed-launch `agent` pack.
- `extend` — start from the managed-launch default and append selected packs.
- `replace` — use exactly the selected packs.
- `none` — install no current Houmao-owned system skills.

Launch profiles may store profile-owned policy under `defaults.system_skills` with modes:

- `inherit` — use the source recipe or specialist's effective selection.
- `extend` — add selected packs to the source's effective selection.
- `replace` — use exactly the selected packs from the profile.
- `none` — install no current Houmao-owned system skills.

Pack ids are validated against the versioned manifest. On rebuilt homes (`project agents rebuild`), Houmao synchronizes the config-owned standalone paths to the effective pack selection while preserving unrelated user skills. Registered project skills and profile-private skills cannot use standalone or shared-child names because those surfaces share the visible skill root or parent-scoped routing namespace.

Examples:

```bash
# Store an exact agent-pack selection for launches from a project profile.
houmao-mgr project profile create \
  --name researcher-workspace \
  --specialist researcher \
  --system-skills-mode replace \
  --system-skill-pack agent

# Make an explicit launch dossier project both complete actor packs.
houmao-mgr internals native-agent launch-dossiers set \
  --name researcher \
  --system-skills-mode replace \
  --system-skill-pack admin \
  --system-skill-pack agent

# Disable current Houmao-owned system skills for future launches from a profile.
houmao-mgr project profile set --name minimal --no-system-skills

# Remove profile policy so the profile inherits the source again.
houmao-mgr internals native-agent launch-dossiers set --name researcher --clear-system-skills
```

## Restart Chat-Session Policy

A launch profile may store an optional restart `chat_session` policy under its projected `relaunch` block (configured via `--relaunch-chat-session-mode`, `--relaunch-chat-session-id`, and `--clear-relaunch-chat-session`). The supported modes are:

- `new`: `start` or `restart` starts a fresh provider chat.
- `tool_last_or_new`: `start` or `restart` asks the provider CLI to continue its latest chat when supported, or create one according to the provider's native behavior.
- `exact`: `start` or `restart` resumes the exact provider chat ID stored as `id`.

This policy applies only to future instances created or launched from the profile, and never applies to first launch or to the initial `agents single ... start` of a freshly `create`d agent (`has_started = false`) unless `--chat-session-mode` is passed explicitly. Once the agent has completed its first start (`has_started = true`), subsequent `stop` + `start` or `restart` invocations honor the stored policy. It does not mutate already-running agents, recipes, specialists, or the provider's own chat store. A direct `houmao-mgr agents single --agent-name <name> start|restart --chat-session-mode ...` or `houmao-mgr agents self restart --chat-session-mode ...` override wins for that one invocation and does not rewrite the stored profile.

When an operator updates a `stopped` home with `houmao-mgr project agents rebuild --agent-id <id> --profile <name>`, Houmao preserves provider-local history and `has_started` on disk; the following `agents single --agent-id <id> start` applies first-launch `new` semantics if the agent has never started yet, or the stored restart policy if it has already run once.

## Prompt Overlays

A launch profile may declare a prompt overlay. The supported modes are:

- `append` — the effective role prompt is the source role prompt followed by the overlay text.
- `replace` — the effective role prompt is the overlay text instead of the source role prompt.

The effective role prompt is composed once, **before** backend-specific role injection planning begins. Resumed turns do not replay the overlay as a separate second bootstrap step. From the backend's perspective, the prompt overlay is part of the role prompt that role injection plans against.

Prompt overlays are inline text or a referenced file. File-backed overlays remain managed content under the overlay-owned content roots, and the catalog stores only the reference; the catalog does not duplicate large overlay payloads inside the SQLite store itself.

## Gateway Mail-Notifier Appendix Defaults

A launch profile may store a gateway mail-notifier appendix default. This is not part of the birth-time role prompt. Instead, launch-time materialization writes the appendix into the new session's runtime-owned gateway mail-notifier state, with notifier polling still disabled unless separately enabled.

The stored appendix becomes the default runtime guidance used later when that session's gateway mail-notifier renders a wake-up prompt. Live notifier edits are runtime-owned: `houmao-mgr agents single --agent-name <name> gateway mail-notifier enable --appendix-text ...` or `houmao-mgr agents self gateway mail-notifier enable --appendix-text ...` can replace or clear the running session's appendix, but it never rewrites the stored launch profile.

Both profile lanes expose the same stored default:

- Easy lane: `houmao-mgr project profile create|set --gateway-mail-notifier-appendix-text <text>`.
- Explicit lane: `houmao-mgr internals native-agent launch-dossiers add|set --gateway-mail-notifier-appendix-text <text>`.

Patch commands preserve the stored appendix when the flag is omitted. Use `--clear-gateway-mail-notifier-appendix` on the matching `set` command to remove the profile-owned default from future launches.

## Memo Seeds

A launch profile may also declare a **memo seed**. Unlike a prompt overlay, a memo seed does not change the role prompt. Instead it writes managed-memory content into the launched agent's fixed `houmao-memo.md` file and/or contained `pages/` tree.

Memo seeds are applied **before** prompt composition and provider startup. That means the managed prompt header, prompt overlay, and provider bootstrap all see the already-seeded `houmao-memo.md` path and page tree. Launch-time direct overrides such as `--name`, `--auth`, `--workdir`, or prompt appendix flags do not rewrite the stored memo seed, and direct `project agents launch --specialist ...` launches do not apply one because no reusable project profile was selected.

Supported seed source forms are:

- `--memo-seed-text` — inline memo text stored as managed file-backed content.
- `--memo-seed-file` — one UTF-8 text file stored as managed file-backed content.
- `--memo-seed-dir` — one directory tree stored as managed tree-backed content.

Directory seeds are intentionally narrow. The top level may contain only `houmao-memo.md` and/or `pages/`. `houmao-memo.md` seeds the fixed memo file. `pages/` seeds contained memory pages. All files must be UTF-8 text without NUL bytes, and symlinks are rejected.

The seed source controls which managed-memory components are replaced. Text and file seeds touch only `houmao-memo.md`. Directory seeds touch `houmao-memo.md` only when the seed directory contains `houmao-memo.md`, and touch pages only when the seed directory contains `pages/`. Omitted components are left unchanged.

Memo seeds always use source-scoped replacement semantics. A memo-only seed replaces only `houmao-memo.md` and preserves pages. A pages-only directory seed clears then rewrites only `pages/` and preserves `houmao-memo.md`. A directory seed containing both `houmao-memo.md` and `pages/` replaces both represented components.

This means `--memo-seed-text ''` stores an intentional empty memo seed for future profile-backed launches without clearing pages. `--clear-memo-seed` is different: it removes the stored profile seed configuration, so future launches do not apply a memo seed at all. To replace pages only, use `--memo-seed-dir` with a directory that contains `pages/` and omits `houmao-memo.md`; an empty `pages/` directory is an explicit request to clear pages.

Memo seeds and prompt overlays are complementary. Use a prompt overlay when you want to change the launch prompt seen by the provider. Use a memo seed when you want durable managed-memory state available inside the agent workspace from the first turn onward.

## Managed Prompt Header

Managed launches render one short Houmao-owned prompt header by default. For current managed launches, the final prompt is rooted at `<houmao_system_prompt>`, the header appears in `<managed_header>`, and the remaining prompt content appears in `<prompt_body>` with blank-line separation between container tags and sibling sections. The header tells the agent that it is Houmao-managed, includes the resolved managed-agent name and ID, points the agent at the resolved absolute `houmao-memo.md` file with separated read-every-turn and write-sparingly rules, directs Houmao-related actions to look for installed `houmao-*` skills (especially entrypoint skills) for guidance first before executing via `houmao-mgr` and supported Houmao interfaces, and tells it not to probe raw `tmux` sessions or internal runtime files when a supported Houmao skill or command exists. The header stays general-purpose through the `houmao-*` pattern and does not name individual packaged guidance entries.

Prompt composition order is:

1. source role prompt,
2. launch-profile prompt overlay resolution,
3. one-shot launch appendix append when `project agents launch` supplies `--append-system-prompt-text` or `--append-system-prompt-file`,
4. structured render into `<houmao_system_prompt>`,
5. backend-specific prompt injection.

That means backend-specific role injection sees one already-composed effective launch prompt. The runtime does not replay the managed header, overlay, or appendix later as separate bootstrap turns.

The launch appendix is launch-owned and append-only in this workflow. It affects only the current launch, appears after the resolved profile overlay inside `<prompt_body>`, and never rewrites the source role prompt or the stored launch profile.

The managed header is controlled by the same precedence model as other birth-time launch defaults:

- direct launch-time override via `--managed-header` or `--no-managed-header`,
- stored launch-profile policy (`inherit`, `enabled`, `disabled`),
- default enabled behavior when neither of the above forces a result.

`inherit` means "use the default enabled behavior." If you need a role to stay effectively promptless or you want one launch to skip the Houmao-owned prelude, use `--no-managed-header` for that launch or store `disabled` on the relevant launch profile.

Individual header sections are controlled separately with repeatable `--managed-header-section SECTION=enabled|disabled` on `houmao-mgr project agents launch`, `houmao-mgr internals native-agent launch-dossiers add|set`, and `houmao-mgr project profile create|set`. Stored profile section policy is sparse: omitted sections use their defaults, `identity`, `memo-cue`, `houmao-runtime-guidance`, and `automation-notice` default enabled, and `task-reminder` plus `mail-ack` default disabled. `--clear-managed-header-section SECTION` removes one stored section policy entry on profile `set`, and `--clear-managed-header-sections` removes all stored section policy entries. Whole-header policy remains the outer gate, so `--no-managed-header` suppresses rendering even if one or more sections resolve enabled.

## Launch-Profile Provenance In Inspection Output

When a managed agent was launched from a reusable launch profile, the build manifest and the runtime launch metadata preserve secret-free provenance sufficient for inspection and replay:

- whether the launch originated from a specialist source or a recipe source,
- whether the birth-time reusable config came from an project profile or an explicit launch profile,
- the originating profile name when available,
- whether a profile-owned gateway mail-notifier appendix default was present.

Inspection commands surface that provenance:

- `houmao-mgr project agents list` and `houmao-mgr project agents get` report the originating project-profile identity when runtime-backed state makes it resolvable, and continue to report the originating specialist when available.
- `houmao-mgr agents single --agent-name <name> state` and `houmao-mgr agents global list` report the same lane and profile information for explicit profile-backed managed agents.
- Inspection output never includes secret credential values inline; auth is reported by display name only.

## Picking A Lane

Use the easy lane (`project specialist` plus `project profile`) when:

- you want one specialist with a small set of opinionated defaults,
- you want the same specialist created or launched with the same managed-agent name, workdir, mailbox, and credential lane each time,
- you do not want to hand-author the underlying recipe.

Use the explicit lane (`internals native-agent recipes` plus `internals native-agent launch-dossiers`) when:

- you need precise control over the source recipe (skills list, setup bundle, prompt-mode default, mailbox-source declaration, etc.),
- you want birth-time defaults that are intentionally low-level and visible,
- the team checks recipes into the project so the easy lane's specialist convenience layer is not the right authoring surface.

Both lanes can coexist in the same project overlay. The shared catalog model keeps each lane explicit, so incompatible pre-1.0 catalog changes should be handled by recreating the affected project overlay instead of relying on an in-place migration.

## Editing Profiles

Direct launch-time overrides and stored profile edits are separate. `project agents launch ... --workdir <path>` affects only that launch; it does not rewrite the reusable profile.

Use the patch command for ordinary stored-default edits:

```bash
# Easy lane
houmao-mgr project profile set --name <profile> --workdir /repos/next-target

# Explicit lane
houmao-mgr internals native-agent launch-dossiers set --name <profile> --workdir /repos/next-target
```

Patch commands preserve unspecified stored fields, so existing managed system-skill policy, mailbox config, prompt overlay, gateway mail-notifier appendix, memo seed, managed-header whole-header policy, managed-header section policy, and other advanced blocks remain in place unless you pass the matching `--clear-*` option.

Use same-name replacement only when you want recreate semantics:

```bash
# Easy lane replacement
houmao-mgr project profile create --name <profile> --specialist <specialist> --yes

# Explicit lane replacement
houmao-mgr internals native-agent launch-dossiers add --name <profile> --recipe <recipe> --yes
```

Replacement is lane-bounded and clears omitted optional fields, including any previously stored managed system-skill policy, gateway mail-notifier appendix, or memo seed. An project-profile replacement cannot replace an explicit recipe-backed launch profile with the same name, and an explicit launch-profile replacement cannot replace an project profile.

## CLI Surfaces

Canonical authoring surfaces:

```bash
# Easy lane
houmao-mgr project specialist create --name <name> --tool <tool> ...
houmao-mgr project profile create --name <profile> --specialist <name> ...
houmao-mgr project profile set --name <profile> ...
houmao-mgr project agents create --profile <profile>            # materialize stopped home
houmao-mgr project agents launch --profile <profile>            # fresh birth (create + start)
houmao-mgr project agents rebuild --agent-id <id> --profile <profile>  # update stopped home in place
houmao-mgr project agents launch --specialist <name> --name <managed-name>

# Explicit lane
houmao-mgr internals native-agent recipes add --name <recipe> --role <role> --tool <tool> ...
houmao-mgr internals native-agent launch-dossiers add --name <profile> --recipe <recipe> ...
```

`--profile` and `--specialist` cannot be combined on `project agents create`, `project agents launch`, or `project agents rebuild`. Root/global/single `agents launch` paths are not maintained public launch paths.

Use `project agents rebuild --agent-id <id>` followed by `agents single --agent-id <id> start` when you want updated birth inputs applied to a `stopped` agent's preserved home. Use `agents single --agent-id <id> start` to start a `stopped` agent without rebuilding its home, and `agents single --agent-id <id> restart` (or `agents self restart`) to restart or recover an `active` agent in place. For a clean replacement, run `agents single --agent-id <id> remove --force --purge` before `project agents launch`.

`project agents presets ...` remains valid as a compatibility alias for the same files that `internals native-agent recipes ...` administers; both names map to `.houmao/agents/presets/<name>.yaml`.

For full option tables and edge cases, see the [`houmao-mgr` CLI reference](../reference/cli/houmao-mgr.md).

## See Also

- [Easy Specialists](easy-specialists.md) — operator workflow for the easy lane (specialist → optional project profile → instance).
- [Agent Definition Directory](agent-definitions.md) — directory layout, projection paths, and the canonical recipe authoring path.
- [Managed Agent Memory](managed-memory-dirs.md) — memory roots, free-form memo files, pages, and default paths.
- [`houmao-mgr` CLI reference](../reference/cli/houmao-mgr.md) — authoritative option tables for `project profile`, `project agents launch`, and `internals native-agent launch-dossiers`.
- [Launch Overrides](../reference/build-phase/launch-overrides.md) — how launch-profile defaults compose with adapter defaults and direct overrides during build.
- [Launch Plan](../reference/run-phase/launch-plan.md) — how launch-profile-derived inputs flow through the manifest into the run-phase `LaunchPlan`.
