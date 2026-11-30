---
metadata:
  skill_invocation_notation: >
    Top-level skill entrypoints use SKILL.md. Parent-scoped subskill entrypoints use
    SKILL-MAIN.md and are loaded explicitly through their parent; nested SKILL.md is
    accepted only as legacy input when SKILL-MAIN.md is absent.
    Skill and subskill entrypoints use bare object paths: `X` invokes skill X and
    `X->Y->Z` invokes subskill Z. Subcommands use parenthesized components:
    `X->cmd()` invokes a direct subcommand, `X->Y->cmd()` invokes a subcommand of
    subskill Y, and `X->parent()->child()` invokes child subcommand child exposed
    by parent subcommand parent. Intermediate subcommands act as object generators.
    Forms such as `X()` and `X->Y()` are invalid for skill or subskill entrypoints.
---

# Messaging Intent Matrix

Use this table when you know what you want to do but need the supported Houmao surface that matches that intent.

For generic read-only managed-agent inspection that is not inseparable from a messaging workflow, use `houmao-shared-routines->houmao-agent-inspect` instead of this matrix.

| Intent | Preferred CLI Surface | Preferred HTTP Surface | Notes |
| --- | --- | --- | --- |
| Discover target and capability | `agents single ... state`, `agents single ... gateway status`, or `agents single ... email resolve-live` | `GET /houmao/agents/{agent_ref}`, `GET /gateway`, `GET /mail/resolve-live` | Query only the evidence the request needs. |
| Attributed peer/caller work request | `agents single ... work submit --text <task>` | Gateway `agent.request.submit` (live or `--passive-url`) | Allowed under default `agent-requester` group; auto-signs with current managed session when `--source-agent-id` and `--unsigned` are omitted. |
| Ordinary verbatim prompt turn | `agents single ... control prompt` or `agents self control prompt` | `POST /houmao/agents/{agent_ref}/gateway/control/prompt` | Requires `agent-operator` on keyed gateways; supports `tui`, `headless`, `service`, and `web` (`claude`, `codex`, `dsh`, `kimi`). |
| Transport-neutral interrupt | `agents single ... control interrupt` or `agents self control interrupt` | `POST /houmao/agents/{agent_ref}/gateway/control/interrupt` | Use this for ordinary interrupt requests across TUI and headless transports. TUI interrupt means best-effort `Escape`; headless interrupt targets active execution and may no-op when idle. |
| Submit while busy only when no provider prompt is pending | `agents single ... control prompt --admission-policy if-no-pending` or the matching `agents self` path | Schema-v2 `POST /houmao/agents/{agent_ref}/gateway/control/prompt` with `admission_policy=if_no_pending` | Pending `yes` or `unknown` backs off. The decision is observational, not a reservation. |
| Submit regardless of tracked TUI posture | `agents single ... control prompt --admission-policy always` or the matching `agents self` path | Schema-v2 `POST /houmao/agents/{agent_ref}/gateway/control/prompt` with `admission_policy=always` | Use only when the caller explicitly wants to bypass readiness and provider-pending checks. Structural gateway checks still apply. |
| Gateway-durable prompt or interrupt | `control prompt --dispatch queued` or `control interrupt --dispatch queued` | `POST /gateway/control/{prompt,interrupt}` with `dispatch=queued` | Queue acceptance and provider-native pending state are separate observations. |
| Gateway-owned TUI inspection or prompt provenance | `agents single ... gateway tui state|history|note-prompt` or `agents self gateway tui ...` | `GET /gateway/tui/state`, `GET /gateway/tui/history`, `POST /gateway/tui/note-prompt` | Inspection and provenance, not the default prompt-turn path. |
| Exact raw control input | `agents single ... gateway send-keys` or `agents self gateway send-keys` | `POST /houmao/agents/{agent_ref}/gateway/control/send-keys` | Use for slash menus, arrows, `Escape`, or partial typing. |
| Mailbox handoff | `agents single ... email resolve-live` for recipient contact | `GET /mail/resolve-live` | For ordinary mail, use published contact and hand off to the sender's `agents self email send --channel <channel>` workflow. A notifier round uses its verified live gateway. |
| Reset context and send immediately | `control prompt --chat-session-mode new --text TEXT` | `POST /houmao/agents/{agent_ref}/gateway/control/prompt` with `chat_session.mode = "new"` | Direct gateway `/v1/control/prompt` is lower-level fallback only when the exact live base URL is already known. |
| Prepare next headless prompt session without sending now | no first-class CLI flag today | `POST /houmao/agents/{agent_ref}/gateway/control/headless/next-prompt-session` | Direct gateway `/v1/control/headless/next-prompt-session` is the lower-level fallback only when the exact live base URL is already known. |
| CCCC group chat | `houmao-mgr agents self chat` | `/v1/plugins/{instance}/chat/*` | List unread previews and use their handles to read, mark and reply. See `houmao-shared-routines->houmao-agent-gateway`. |
