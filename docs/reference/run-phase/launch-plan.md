# Launch Plan

Module: `src/houmao/agents/realm_controller/launch_plan.py` — Launch-plan composition for brain + role inputs.

The launch plan is the bridge between Houmao's build phase and run phase. It takes a built brain manifest and a role package, resolves environment variables, merges launch overrides, binds mailbox configuration, and produces a fully resolved, backend-specific plan that a session backend can execute directly.

For operator prompt policy, the launch plan consumes the manifest's resolved `launch_policy.operator_prompt_mode` intent. Current builds resolve omission to `unattended`, while `as_is` means launch-plan composition leaves provider startup posture untouched.

## Resolution pipeline

```mermaid
flowchart TD
    REQ["LaunchPlanRequest<br/>(manifest + role +<br/>backend + working_dir)"]
    EXT["Extract manifest fields<br/>(tool, executable, home_path)"]
    ENV["Resolve env vars<br/>(parse credential env,<br/>filter by allowlist)"]
    MBX["Add mailbox bindings<br/>(if configured)"]
    ROLE["Plan role injection<br/>(backend-specific method)"]
    MERGE["Resolve launch behavior<br/>(merge adapter + recipe +<br/>direct overrides)"]
    POL["Apply launch policy<br/>(operator_prompt_mode<br/>→ final args)"]
    OUT["LaunchPlan output"]

    REQ --> EXT --> ENV --> MBX --> ROLE --> MERGE --> POL --> OUT
```

## LaunchPlanRequest

`LaunchPlanRequest` is a frozen dataclass that captures everything needed to compose a launch plan.

| Field | Type | Description |
|---|---|---|
| `brain_manifest` | `dict[str, Any]` | Loaded brain manifest (output of the build phase) |
| `role_package` | `RolePackage` | Loaded role prompt containing `role_name`, `system_prompt`, and `path` |
| `backend` | `BackendKind` | Target backend for the session |
| `working_directory` | `Path` | Working directory for the agent process |
| `mailbox` | `MailboxResolvedConfig \| None` | Optional resolved mailbox configuration for inter-agent messaging |
| `intent` | `LaunchPolicyApplicationKind` | Launch intent; defaults to `"provider_start"` |

## build_launch_plan

```python
def build_launch_plan(request: LaunchPlanRequest) -> LaunchPlan
```

Composes a backend-specific launch plan from the given request. The function performs the following steps:

1. **Resolves allowlisted environment variables** from the brain home directory, ensuring only declared env vars are propagated to the agent process.
2. **Merges launch overrides** from the brain manifest with backend-specific typed-parameter translation (e.g., translating generic override keys into CLI flags appropriate for the target backend).
3. **Binds mailbox configuration** when inter-agent messaging is requested.
4. **Applies the role injection strategy** appropriate for the target backend (see [Role Injection](role-injection.md)).

The result is a fully resolved `LaunchPlan` that a backend can execute without further interpretation. The runtime `LaunchPlan` is derived and ephemeral; it is **not** a user-authored object and is not persisted as project-local source.

### Launch-profile inputs flow through the manifest

When a managed agent was launched from a reusable launch profile (either an easy `project profile` or an explicit `internals native-agent launch-dossiers`), the build manifest carries launch-profile-derived inputs into run-phase resolution. At minimum, the following profile-owned values reach the manifest before `build_launch_plan` consumes it:

- effective auth selection (rendered by auth display name; secrets remain in the auth bundle, never inline, and stored relationships resolve through auth-profile identity),
- operator prompt-mode intent (`unattended` or `as_is`),
- durable non-secret env records,
- requested and resolved managed system-skill policy provenance, including source/profile policy payloads and resolved installed Houmao-owned skill names,
- declarative mailbox configuration (transport, root, address, principal, Stalwart-only fields when applicable),
- managed-agent identity defaults (`agent_name`, optionally `agent_id`),
- the **effective launch prompt** — prompt composition happens in this order: source role prompt, launch-profile prompt overlay resolution, launch-owned appendix append when present, structured render into `<houmao_system_prompt>`, then backend-specific role injection. The runtime does not replay the overlay, appendix, or managed header later as separate bootstrap steps on resumed turns.
- secret-free `inputs.houmao_system_prompt_layout` metadata describing the rendered structured prompt layout for new builds.
- secret-free restart chat-session policy, when the launch profile stores one. This policy is not consumed during first launch or the initial `start` of a freshly `create`d agent; the runtime reads it on subsequent `agents single ... start`, `agents single ... restart`, and `agents self restart` invocations when no direct `--chat-session-mode` override is supplied.

The build manifest and the resulting runtime launch metadata also preserve secret-free **launch-profile provenance** sufficient for inspection and replay: the source lane (specialist or recipe), the birth-time lane (`easy_profile` or `launch_profile`), and the originating profile name when available. Inspection commands such as `houmao-mgr agents single ... state`, `houmao-mgr agents global list`, and the easy `houmao-mgr project agents get|list` surfaces report that provenance.

For the shared conceptual model that ties launch profiles to this run-phase composition step, see [Launch Profiles](../../getting-started/launch-profiles.md).

## LaunchPlan

`LaunchPlan` is a frozen dataclass representing the fully resolved, ready-to-execute launch configuration.

| Field | Type | Description |
|---|---|---|
| `backend` | `BackendKind` | Target backend |
| `executable` | `str` | Resolved executable path or command |
| `args` | `list[str]` | Command-line arguments for the agent process |
| `working_directory` | `Path` | Working directory for the agent process |
| `home_env_var` | `str` | Environment variable name pointing to the runtime home (e.g., `CODEX_HOME`) |
| `home_path` | `Path` | Absolute path to the runtime home directory |
| `env` | `dict[str, str]` | Effective native process environment, including values saved in the owner-private launch record |
| `public_env` | `dict[str, str] \| None` | Launch values selected for publication to the owning tmux session |
| `env_var_names` | `list[str]` | Auditable names of durable launch inputs |
| `role_injection` | `RoleInjectionPlan` | Backend-specific role injection plan (see [Role Injection](role-injection.md)) |
| `metadata` | `dict[str, Any]` | Additional metadata carried through from the brain manifest. When the launch came from a reusable launch profile, this carries secret-free launch-profile provenance such as the profile name, the profile lane (`easy_profile` or `launch_profile`), the source kind (`specialist` or `recipe`), and prompt-overlay metadata. |
| `mailbox` | `MailboxResolvedConfig \| None` | Resolved mailbox configuration, if any |
| `launch_policy_provenance` | `LaunchPolicyProvenance \| None` | Provenance information for the applied launch policy |

### Managed Launch Environment

Houmao starts the provider with an owner-side baseline, declared settings, and runtime bindings. Declare ordinary non-secret settings in a specialist or launch profile to keep them across `start` and `restart`. For one live generation, use `houmao-mgr project agents launch --env-set NAME=value` or `--env-set NAME` to resolve a value from the execution owner's environment (`create` and `rebuild` reject `--env-set`). One-off settings override ordinary durable settings with the same name and expire on later `start` or `restart`.

Declared non-secret values are visible in the owning tmux session and to the provider and its tools. Supply API keys and other credentials through the selected auth bundle. Houmao delivers credential values through the owner-private launch inputs and keeps them out of tmux publication and public runtime metadata. Assignments using runtime-owned names or selected credential bindings fail with a diagnostic that names the variable.

### Kimi Config and Environment Ownership

Use native Kimi TOML for model catalogs, provider routing, thinking, telemetry, and runtime preferences with persistent settings. Examples include `[loop_control].max_steps_per_turn`, `[mcp].startup_timeout_ms`, and `[identity].name`. Set background-task preferences in the `[task]` or `[background]` table supported by the installed Kimi version. Launch records and one-off assignments using the corresponding environment names fail with a diagnostic pointing to the native setting. Fresh launch, `start`, and `restart` clear inherited values for those names from the owned tmux session. [Kimi configuration reference](https://github.com/MoonshotAI/kimi-code/blob/56145f849caa305d42acd09b67fb65d11146f887/docs/en/configuration/config-files.md)

The provider receives explicitly referenced credentials and selected sampling and completion-cap variables through private launch inputs. `KIMI_CODE_HOME` and startup controls remain process inputs. See [current reasoning projection](../build-phase/launch-policy.md#current-reasoning-projection) for the setup and credential config precedence.

### Kimi TUI unattended launch ownership

For Kimi Code 2.1.1 or later, `build_launch_plan()` records the resolved TUI permission mode and produces the native `--auto` or `--yolo` flag when applicable. Unattended launch requires `auto`. With `as_is`, an explicit `manual` setting uses the native home configuration on fresh TUI startup. An omitted field uses the native approval behavior. Policy takes effect before managed conversation starts.

For both `kimi_headless` and Kimi `local_interactive`, provider-start planning verifies `$KIMI_CODE_HOME/SYSTEM.md` immediately before launch and repairs drift to the canonical `${base_prompt}` plus complete effective-prompt form. `metadata.native_system_prompt` records the method, relative path, projection state, effective and rendered hashes, built-in-prompt preservation, engine requirement, detected provider version, and validation result. The final environment always contains `KIMI_CODE_LEGACY_FLAG=0`; a later truthy runtime override fails before process start.

### Hermes Launch Inputs

Houmao resolves `hermes` with `command -v hermes` in the selected execution context. Service mode is the default. Select `tui` for the native terminal or `headless` for one-shot JSONL turns. The passive headless launch endpoint selects headless explicitly.

Set `model.name` and `tool_params.base_url` to the model and its OpenAI-compatible Chat Completions endpoint. The selected credential bundle supplies `HERMES_MANAGED_API_KEY`. Houmao writes the role to `SOUL.md`, projects skills into `skills/`, and writes the route and credential reference to `config.yaml` in the private Hermes home. Choose the route at create or launch. To change it for an existing agent, stop the agent, run `project agents rebuild`, and run `agents single ... start` (or remove and launch a new session).

### Codex App-Server TUI Launch Plans

Codex `tui` mode defaults to the structured `codex_app_server_tui` backend. When `build_launch_plan()` composes a `codex_app_server_tui` plan, it validates the `CODEX_HOME` selector, resolves the Codex executable, verifies version `>=0.170.0`, and validates credential readiness before writing to the private home. Unattended plans apply the `codex-app-server-unattended-0.170-plus` launch-policy strategy to pre-seed workspace trust (`projects.<resolved_workdir>.trust_level = "trusted"`), notice and tooltip suppression (`notice.hide_full_access_warning = true`, `tui.show_tooltips = false`), and legacy model migration state in private `CODEX_HOME/config.toml`. The app-server command receives no legacy TUI CLI flags.

The resulting `LaunchPlan` sets `mode="tui"`, `native_surface_kind="terminal"` (backing `TerminalNativeSurfaceV1`), `args=["app-server", "--listen", "unix://"]`, `role_injection.method="native_developer_instructions"`, and `env["CODEX_HOME"]` pointing to the resolved private home. Under `metadata["codex_app_server"]`, the plan records the verified version, `operator_prompt_mode`, private `thread_config`, resolved `permissions`, `multi_client=True`, and `listen_url="unix://"`. A companion `metadata["codex_app_server_tui"]` entry records the version, prompt mode, `listen_url`, `remote_url`, `control_socket_path` (`<CODEX_HOME>/app-server-control/app-server-control.sock`), and `tui_attach_command_template` (`[executable, "resume", "{thread_id}", "--remote", "unix://"]`). Runtime backends call `codex_app_server_tui_attach_command_for_plan()` or `build_codex_app_server_tui_attach_command()` with the bound thread identifier to launch the stock Codex TUI in the primary tmux pane.

### Legacy Codex Local-Interactive Gating

Legacy parser-backed Codex TUI tracking (`tool="codex"`, `backend="local_interactive"`) is deprecated and blocked by default during launch-plan composition and permission preflight. Calling `build_launch_plan()` or `preflight_launch_permissions()` for Codex `local_interactive` fails with `LaunchPlanError` and migration guidance unless `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is truthy (`1`, `true`, `yes`, or `on`, case-insensitive). When that override is enabled, `build_launch_plan()` logs the canonical retirement warning, stores the warning text under `metadata["codex_legacy_tui_tracking_warning"]`, and enforces the `>=0.170.0` Codex version floor.

## Run-Mode Resolution

Run-mode selection lives in `houmao.agents.realm_controller.run_modes.resolve_run_mode()`. Each managed tool maps qualified modes (`headless`, `service`, `tui`, `web`) to a concrete backend before `build_launch_plan()` runs:

| Tool | `headless` | `service` | `tui` | `web` |
|---|---|---|---|---|
| `claude` | `claude_headless` | (unsupported) | `local_interactive` | (unsupported) |
| `codex` | `codex_headless` | `codex_app_server` | `codex_app_server_tui` (`local_interactive` only with `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`) | (unsupported) |
| `dsh` | `dsh_headless` | `dsh_acp` | (unsupported) | `dsh_web` |
| `hermes` | `hermes_headless` | `hermes_service` | `hermes_tui` | (unsupported) |
| `kimi` | `kimi_headless` | `kimi_acp` | `local_interactive` | `kimi_web` |

## See also

- [Backends](backends.md) — backend implementations that execute a `LaunchPlan`
- [Role Injection](role-injection.md) — how role prompts are delivered per backend
- [Session Lifecycle](session-lifecycle.md) — how launch plans are used to start and resume sessions
