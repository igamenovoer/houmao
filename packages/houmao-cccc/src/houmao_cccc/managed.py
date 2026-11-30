"""Static managed command descriptions for CCCC Actors and deferred correspondence."""

from __future__ import annotations

from typing import Literal

from houmao.gateway.plugins.commands import (
    CommandContribution,
    CommandInput,
    ManagedCommand,
    ReturnClass,
)

from houmao_cccc.results import RESULTS

HANDLE = CommandInput(
    name="handle",
    instance_pattern=r"msg_(?P<instance>[a-z][a-z0-9-]{0,62})\.[A-Za-z0-9_-]{1,128}",
    location="path",
    positional=True,
    required=True,
    help="Message handle from inbox, history, or a stored receipt.",
)
OPERATION = CommandInput(
    name="operation_id",
    location="path",
    positional=True,
    required=True,
    help="Original operation ID.",
)
TO = CommandInput(
    name="to",
    required=True,
    repeated=True,
    help="Address a CCCC Actor. Repeat for additional Actors.",
)
TEXT = CommandInput(name="text", required=True, help="Exact message text.")
LIMIT = CommandInput(name="limit", kind="integer", location="query", help="Maximum number of rows.")
BUDGET = CommandInput(
    name="max_bytes", kind="integer", location="query", help="Maximum encoded response bytes."
)
CURSOR = CommandInput(
    name="cursor", location="query", help="Continue the previous page under the same scope."
)
PAGE = (LIMIT, BUDGET, CURSOR)
HISTORY_HELP = "Select a current handle from houmao-mgr agents self chat history."
SEND_HELP = "Use houmao-mgr agents self chat members to select addressable Actors."


def _command(
    group: str,
    name: str,
    method: Literal["GET", "PUT", "POST"],
    path: str,
    effects: tuple[str, ...],
    help_text: str,
    *,
    result: ReturnClass = "metadata",
    inputs: tuple[CommandInput, ...] = (),
    recovery: str = HISTORY_HELP,
    allocate: bool = False,
    binding: bool = False,
    cursor: bool = False,
) -> ManagedCommand:
    """Bind a manager invocation to its receiver-independent interface."""

    scope_help = f"Select the Group with --instance NAME on agents self {group}. The gateway supplies its connection credentials."
    corrections = dict.fromkeys(
        ("group", "--group", "connection_token", "--connection-token", "token", "--token"),
        scope_help,
    )
    corrections.update(
        dict.fromkeys(
            (
                "message_handle_stale",
                "invalid_message_handle",
                "handle_instance_mismatch",
                "event_not_found",
            ),
            HISTORY_HELP,
        )
    )
    corrections.update(
        dict.fromkeys(
            ("unknown_actor", "actor_not_found", "invalid_recipient", "unsupported_recipient"),
            SEND_HELP,
        )
    )
    if cursor:
        corrections["cursor_conflict"] = (
            "Inspect the original binding with houmao-mgr agents self cccc-mail cursor."
        )
    if (group, name) == ("chat", "send"):
        corrections.update(
            {
                "--mode": "Omit --mode for an ordinary update or use --request-reply to request a reply.",
                "mode": "Omit mode for an ordinary update or set request_reply to true.",
                "concrete_recipients_required": "List Actors with houmao-mgr agents self chat members, then repeat --to ACTOR for each requested reply.",
            }
        )
    uncertain = None
    if allocate:
        if group == "chat":
            uncertain = "houmao-mgr agents self operations reconcile {operation_id}"
        elif cursor:
            uncertain = "houmao-mgr agents self cccc-mail{selector} receipt {operation_id}"
        else:
            uncertain = "houmao-mgr agents self cccc-mail{selector} history"
    return ManagedCommand(
        operation_id=group + "." + name,
        result_model=RESULTS.get(group + "." + name),
        command=(group, name),
        method=method,
        path=path,
        effects=tuple("plugin.cccc." + effect for effect in effects),
        availability="provider",
        help=help_text,
        return_class=result,
        parameters=inputs,
        recovery=recovery,
        corrections=corrections,
        uncertain_command=uncertain,
        uncertain_action="reconcile" if group == "chat" or cursor else "inspect",
        lookup_operation=group == "operations",
        text_body=group == "chat" and name == "get-body",
        managed_operation_id=allocate,
        binding_precondition=binding,
        cursor_precondition=cursor,
    )


commands = CommandContribution(
    implementation="cccc",
    operations=(
        _command(
            "chat",
            "members",
            "GET",
            "/chat/members",
            ("members.read",),
            "List addressable Actors in the selected Group.",
            recovery=SEND_HELP,
        ),
        _command(
            "chat",
            "inbox",
            "GET",
            "/chat/inbox",
            ("chat.inbox.read", "messages.read"),
            "List unread, addressed message previews.",
            inputs=PAGE,
            result="preview",
        ),
        _command(
            "chat",
            "history",
            "GET",
            "/chat/history",
            ("chat.history.read", "messages.read"),
            "List previews of visible ordinary conversation.",
            inputs=PAGE,
            result="preview",
        ),
        _command(
            "chat",
            "preview",
            "GET",
            "/chat/messages/{handle}",
            ("messages.read",),
            "Inspect the first 50 Unicode code points and full-body MD5.",
            inputs=(HANDLE,),
            result="preview",
        ),
        _command(
            "chat",
            "get-body",
            "GET",
            "/chat/messages/{handle}/body",
            ("messages.read",),
            "Write the complete original UTF-8 body to stdout.",
            inputs=(HANDLE,),
            result="body",
        ),
        _command(
            "chat",
            "send",
            "POST",
            "/chat/messages",
            ("chat.send",),
            "Send to one or more CCCC Actors.",
            inputs=(
                TO,
                TEXT,
                CommandInput(
                    name="request_reply", kind="boolean", help="Request a conversational reply."
                ),
            ),
            result="status_only",
            allocate=True,
            recovery=SEND_HELP,
        ),
        _command(
            "chat",
            "reply",
            "POST",
            "/chat/messages/{handle}/replies",
            ("chat.reply",),
            "Send a linked reply to the original author.",
            inputs=(HANDLE, TEXT),
            result="status_only",
            allocate=True,
        ),
        _command(
            "chat",
            "mark-read",
            "PUT",
            "/chat/messages/{handle}/read",
            ("chat.inbox.ack",),
            "Silently mark the addressed copy read.",
            inputs=(HANDLE,),
            result="status_only",
        ),
        _command(
            "chat",
            "mark-processed",
            "PUT",
            "/chat/messages/{handle}/processed",
            ("chat.processed",),
            "Silently record processing for the addressed Actor.",
            inputs=(HANDLE,),
            result="status_only",
        ),
        _command(
            "chat",
            "progress",
            "GET",
            "/chat/messages/{handle}/progress",
            ("chat.deliveries.read",),
            "Inspect recipient and delivery evidence.",
            inputs=(
                HANDLE,
                CommandInput(
                    name="recipient", location="query", help="Show one recipient's progress."
                ),
                LIMIT,
                CURSOR,
            ),
            result="status_only",
        ),
        _command(
            "operations",
            "reconcile",
            "GET",
            "/chat/operations/{operation_id}",
            ("chat.operations.read",),
            "Look up the original write without sending another message.",
            inputs=(OPERATION,),
            result="status_only",
            recovery="Use the operation ID recorded for the original send or reply.",
        ),
        _command(
            "cccc-mail",
            "status",
            "GET",
            "/mail/status",
            ("mail.status.read",),
            "Inspect deferred Mail status.",
        ),
        _command(
            "cccc-mail",
            "peek",
            "GET",
            "/mail/peek",
            ("mail.peek",),
            "Inspect the next deferred Mail batch without consuming it.",
            inputs=(LIMIT, BUDGET),
            result="body",
        ),
        _command(
            "cccc-mail",
            "cursor",
            "GET",
            "/mail/cursor",
            ("mail.cursor.read",),
            "Inspect the current deferred Mail boundary without advancing it.",
        ),
        _command(
            "cccc-mail",
            "history",
            "GET",
            "/mail/history",
            ("mail.history.read",),
            "Read deferred Mail history without advancing the cursor.",
            inputs=PAGE,
            result="body",
        ),
        _command(
            "cccc-mail",
            "send",
            "POST",
            "/mail/send",
            ("mail.send",),
            "Send deferred correspondence.",
            inputs=(TO, TEXT),
            allocate=True,
            binding=True,
            result="status_only",
        ),
        _command(
            "cccc-mail",
            "reply",
            "POST",
            "/mail/reply",
            ("mail.reply",),
            "Reply to a selected deferred message.",
            inputs=(
                CommandInput(
                    name="event_ref", required=True, help="Deferred Mail event reference."
                ),
                TEXT,
            ),
            allocate=True,
            binding=True,
            result="status_only",
        ),
        _command(
            "cccc-mail",
            "consume",
            "POST",
            "/mail/consume",
            ("mail.read",),
            "Consume the next ordered batch and advance from the observed cursor to its last returned message.",
            inputs=tuple(v.model_copy(update={"location": "body"}) for v in (LIMIT, BUDGET)),
            allocate=True,
            binding=True,
            cursor=True,
            result="body",
        ),
        _command(
            "cccc-mail",
            "receipt",
            "GET",
            "/mail/reads/{operation_id}",
            ("mail.receipt.read",),
            "Look up a prior consuming read without advancing the cursor.",
            inputs=(OPERATION,),
            result="status_only",
        ),
    ),
)
