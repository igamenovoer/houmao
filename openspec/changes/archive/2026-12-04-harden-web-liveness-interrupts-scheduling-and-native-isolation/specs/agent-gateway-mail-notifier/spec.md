# Spec Delta

## ADDED Requirements

### Requirement: Deferred Mail Notifier Channels Wake Promptly on Idle Transitions

When a mail-notifier poll observes mode-eligible open mail and defers with `busy_skip`, the gateway SHALL record an in-memory pending-wakeup state for that channel. Upon idle transition under open admission, the gateway SHALL wake the notifier promptly to re-verify live mailbox state and dispatch ahead of low-priority reminders without waiting a full poll interval, preserving transport unread truth, binding fences, and cycle deduplication.

#### Scenario: Busy-Skipped Mail Delivers Immediately Upon Turn Completion Ahead of Overdue Reminders

- **WHEN** an online or offline mail-notifier poll records `busy_skip` for eligible inbox mail during an active turn
- **AND WHEN** that active turn finishes while an overdue repeating gateway reminder is also waiting
- **THEN** the gateway wakes the mail notifier promptly upon returning to idle, re-verifies live eligible mail from the selected mailbox transport, and dispatches the mail notification before the overdue reminder can run
- **AND THEN** if live re-verification finds the inbox is now empty, the gateway clears the pending-wakeup flag and releases the idle slot to waiting reminders

#### Scenario: Disabling Notifier or Replacing Binding Clears Pending Wakeup

- **WHEN** a channel has a pending deferred-mail wakeup and the caller disables that channel's notifier or replaces its mailbox binding before idle transition
- **THEN** the gateway clears the stale pending-wakeup state and does not dispatch a notification for the retired configuration or binding
