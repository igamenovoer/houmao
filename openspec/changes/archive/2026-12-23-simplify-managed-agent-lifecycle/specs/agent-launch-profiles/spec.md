## MODIFIED Requirements

### Requirement: Launch profiles may store relaunch chat-session policy

The shared launch-profile object family SHALL support an optional restart chat-session policy (`new`, `tool_last_or_new`, or `exact` with non-empty provider session id) under its stored profile namespace. The policy SHALL NOT apply to first launch or the initial `agents single ... start` of a never-started `create`d agent; it SHALL govern subsequent `start` and `restart` invocations unless overridden by `--chat-session-mode`.

#### Scenario: Acceptance criteria

- **GIVEN** a launch profile with or without a stored restart chat-session policy
- **THEN** omitted policy defaults to `new`, inspection reports the stored policy without credentials, patch preserves omitted policy, replacement clears omitted policy, and the stored policy never applies before an agent has completed its first start

#### Scenario: Profile stores latest-chat relaunch policy without changing first launch

- **WHEN** an operator creates launch profile `reviewer` with chat-session mode `tool_last_or_new` and creates or launches an agent from `reviewer`
- **THEN** first launch and the initial `agents single --agent-id <id> start` of a `create`d agent start a fresh chat (`new`)
- **AND THEN** later `stop` + `start` or `restart` without `--chat-session-mode` uses `tool_last_or_new`

#### Scenario: Profile stores exact relaunch policy

- **WHEN** an operator creates launch profile `reviewer` with chat-session mode `exact` and provider session id `abc123`
- **THEN** the stored profile records the exact chat-session policy and inspection reports `abc123` as non-secret configuration

#### Scenario: Replacement clears omitted relaunch chat-session policy

- **WHEN** launch profile `reviewer` stores chat-session mode `tool_last_or_new` and an operator replaces `reviewer` without supplying a chat-session policy
- **THEN** the replacement profile no longer records the prior chat-session policy

#### Scenario: Patch preserves omitted relaunch chat-session policy

- **WHEN** launch profile `reviewer` stores chat-session mode `tool_last_or_new` and an operator patches only the profile workdir
- **THEN** the stored chat-session policy remains associated with `reviewer`
