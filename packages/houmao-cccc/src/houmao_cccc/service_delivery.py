"""Fenced notice handoffs and registration-specific receipt projections."""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field

from houmao_cccc.client import ProviderError
from houmao_cccc.service_mail import peek
from houmao_cccc.service_messages import Data, Messages, generation
from houmao_cccc.service_protocol import LEASE_SECONDS, invalid
from houmao_cccc.service_store import digest, group_scope

_OUTCOMES = {"accepted", "deferred", "refused", "uncertain", "failed"}


@dataclass
class Lease:
    """Manage one finite notice authority for a verified enrollment."""

    enrollment: str
    epoch: int
    transport: str
    tag: str
    identifier: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    deadline: float = field(default_factory=lambda: time.monotonic() + LEASE_SECONDS)
    mail_attempt: str = ""
    mail_sequence: int = 0

    def public(self) -> Data:
        """Project the minimum renewal and fencing fields."""
        return dict(
            lease_id=self.identifier, lease_generation=self.epoch, expires_in_seconds=LEASE_SECONDS
        )

    def check(self, request: Messages, args: Data) -> None:
        """Fence retired workers and prevent lease transfer."""
        if (
            self.deadline <= time.monotonic()
            or self.enrollment != request.client.enrollment_id
            or args.get("lease_id") != self.identifier
            or args.get("lease_generation") != self.epoch
            or args.get("binding_tag", self.tag) != self.tag
        ):
            raise ProviderError("stale_lease", 409)


def notice(request: Messages, lease: Lease, op: str, args: Data) -> Data:
    """Record dispatch authority before handoff and never replay uncertain coverage."""
    scope = request.scope
    dispatch = args.get("dispatch_id")
    if not dispatch:
        raise invalid()
    previous = request.store.one(
        "SELECT * FROM notices WHERE scope=? AND dispatch=?", scope, dispatch
    )
    snapshot = request.snapshot()
    if previous and previous["epoch"] != lease.epoch:
        raise ProviderError("dispatch_conflict", 409)
    if op == "chat.notice.start":
        if previous:
            if previous["watermark"] != args.get("watermark"):
                raise ProviderError("dispatch_conflict", 409)
            return {**json.loads(previous["snapshot"]), "outcome": previous["outcome"]}
        mark = snapshot["watermark"]
        if mark != args.get("watermark"):
            return {**snapshot, "outcome": "stale"}
        if not snapshot["unread_count"]:
            return {**snapshot, "outcome": "empty"}
        if mark <= snapshot["covered_watermark"] and not snapshot["retry_pending"]:
            return {**snapshot, "outcome": "covered"}
        snapshot.update(dispatch_id=dispatch, outcome="started")
        with request.db:
            request.db.execute(
                """INSERT INTO notices(scope,epoch,dispatch,watermark,outcome,snapshot)
                VALUES(?,?,?,?,'started',?)""",
                (scope, lease.epoch, dispatch, mark, json.dumps(snapshot)),
            )
            request.db.execute(
                """INSERT INTO coverage SELECT n.seq,i.seq FROM notices n JOIN inbox i
                ON i.scope=n.scope WHERE n.scope=? AND n.dispatch=? AND i.acknowledged=0
                AND i.seq<=n.watermark""",
                (scope, dispatch),
            )
            request.db.execute(
                "UPDATE registrations SET covered=?,retry=0,revision=revision+1 WHERE scope=?",
                (mark, scope),
            )
        return snapshot
    outcome = args.get("outcome")
    if not previous or outcome not in _OUTCOMES:
        raise ProviderError("dispatch_not_found", 409)
    result = json.loads(previous["snapshot"])
    if previous["settlement"]:
        if previous["settlement"] != digest(args):
            raise ProviderError("dispatch_conflict", 409)
    else:
        with request.db:
            request.db.execute(
                "UPDATE notices SET outcome=?,settlement=? WHERE seq=?",
                (outcome, digest(args), previous["seq"]),
            )
            if outcome == "deferred":
                request.db.execute(
                    "UPDATE registrations SET covered=?,retry=?,revision=revision+1 WHERE scope=? AND covered=?",
                    (
                        result["covered_watermark"],
                        result["retry_pending"],
                        scope,
                        previous["watermark"],
                    ),
                )
    return {**result, "outcome": outcome}


async def mail_offer(request: Messages, lease: Lease) -> Data | None:
    """Offer content-free Mail metadata once per newly observed native burst."""
    row = request.store.state(request.scope)
    event = row["mail_pending"]
    if not event:
        return None
    batch = await peek(request, 200)
    with request.db:
        request.db.execute(
            "UPDATE registrations SET mail_pending='' WHERE scope=?", (request.scope,)
        )
    if not batch["messages"]:
        return None
    lease.mail_attempt = secrets.token_urlsafe(18)
    with request.db:
        request.db.execute(
            "INSERT INTO mail_notices VALUES (?,?,?,?,'started',NULL)",
            (request.scope, event, lease.epoch, lease.mail_attempt),
        )
    lease.mail_sequence += 1
    return dict(
        kind="mail_notice",
        group_id=request.group,
        actor_id=request.actor,
        actor_generation=request.binding.actor_generation,
        lease_generation=lease.epoch,
        remaining_seconds=15,
        event_id=event,
        pending_count=len(batch["messages"]),
        sequence=lease.mail_sequence,
        attempt_id=lease.mail_attempt,
    )


def settle_mail(req: Messages, lease: Lease, args: Data) -> Data:
    """Settle a unique content-free attempt without changing consumption state."""
    attempt = args.get("attempt_id")
    outcome = args.get("outcome")
    row = req.store.one(
        "SELECT rowid,settlement FROM mail_notices WHERE scope=? AND epoch=? AND attempt=?",
        req.scope,
        lease.epoch,
        attempt,
    )
    if (
        not row
        or outcome not in _OUTCOMES
        or (row["settlement"] and row["settlement"] != digest(args))
    ):
        raise ProviderError("attempt_not_found", 409)
    with req.db:
        req.db.execute(
            "UPDATE mail_notices SET outcome=?,settlement=? WHERE rowid=?",
            (outcome, digest(args), row[0]),
        )
    return {"settled": True, "attempt_id": attempt}


def _copy(scope: str, actor: str, gen: str) -> str:
    """Identify a recipient in a pinned Group generation."""
    return digest([scope, actor, gen])


async def delivery(req: Messages, op: str, args: Data) -> Data:
    """Read native status and separately attributed evidence without claiming delivery."""
    event_id = args.get("event_id", "")
    event = await req.exact(event_id, mail=False)
    group = group_scope(req.binding)
    row = req.store.one("SELECT * FROM audience WHERE group_scope=? AND event=?", group, event_id)
    sender = bool(row and row["sender_scope"] == req.scope)
    addressed = req.store.one("SELECT * FROM inbox WHERE scope=? AND event=?", req.scope, event_id)
    if op == "progress.observations":
        stage = args.get("stage")
        evidence = args.get("evidence_kind")
        if (
            not addressed
            or stage not in {"queued", "presented", "processed"}
            or not args.get("evidence_id")
        ):
            raise ProviderError("message_not_addressed", 403)
        if evidence != "harness_observed" and not (
            stage == "processed" and evidence == "agent_reported"
        ):
            raise invalid()
        with req.db:
            req.db.execute(
                "INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?)",
                (req.scope, event_id, stage, evidence, args["evidence_id"]),
            )
        return {"event_id": event_id, "recorded": True, "evidence_id": args["evidence_id"]}
    if not sender and not addressed and not args.get("inspect"):
        raise ProviderError("event_not_found", 404)
    audience: dict[str, str] = json.loads(row["recipients"]) if row else {}
    if not sender and not args.get("inspect"):
        audience = {req.actor: req.binding.actor_generation}
    if op == "chat.retry":
        return _retry(req, event_id, sender, audience, args)
    current = await req.members()
    native: Data = {}
    available = False
    if op == "progress.status":
        try:
            statuses = await req.call("ledger_statuses", event_ids=[event_id])
            native = statuses["statuses"][event_id].get("obligation_status", {})
            available = True
        except (ProviderError, KeyError):
            pass
    attempts: list[Data] = []
    rows: list[Data] = []
    limit = args.get("limit", 50)
    for actor, gen in sorted(audience.items()):
        scope = _copy(group, actor, gen)
        entry = req.store.one("SELECT * FROM inbox WHERE scope=? AND event=?", scope, event_id)
        fields: Data = {"actor_id": actor, "actor_generation": gen}
        milestones: Data = {}
        if entry:
            fields.update(
                inbox_state="available_read" if entry["acknowledged"] else "available_unread",
                retrieved=bool(entry["retrieved"]),
            )
            if entry["acknowledged"]:
                milestones["acknowledged"] = {"evidence_kind": "harness_observed"}
            for record in req.db.execute(
                "SELECT stage,kind FROM observations WHERE scope=? AND event=? ORDER BY kind",
                (scope, event_id),
            ):
                milestones[record["stage"]] = {"evidence_kind": record["kind"]}
            if op == "chat.deliveries":
                for attempt in req.db.execute(
                    "SELECT n.* FROM notices n JOIN coverage c ON n.seq=c.notice WHERE n.scope=? AND c.inbox_seq=? ORDER BY n.seq DESC LIMIT ?",
                    (scope, entry["seq"], limit + 1),
                ):
                    outcome = attempt["outcome"]
                    attempts.append(
                        {
                            **fields,
                            "sequence": attempt["seq"],
                            "event_id": event_id,
                            "state": outcome,
                            "record_kind": "notice",
                            "notice": dict(
                                dispatch_id=attempt["dispatch"],
                                watermark=attempt["watermark"],
                                outcome=outcome,
                            ),
                        }
                    )
                if not any(a["actor_id"] == actor for a in attempts):
                    attempts.append(
                        {**fields, "sequence": 0, "event_id": event_id, "state": "unknown"}
                    )
        facts: Data = {}
        if (actor in current and generation(current[actor]) == gen) or actor == "user":
            facts = {
                k: v
                for k, v in native.get(actor, {}).items()
                if k in {"delivery_state", "replied", "reply_requested", "cancelled"}
            }
        rows.append({**fields, "native": facts, "milestones": milestones})
    if op == "chat.deliveries":
        attempts.sort(key=lambda a: a["sequence"], reverse=True)
        return dict(
            event_id=event["id"], deliveries=attempts[:limit], has_more=len(attempts) > limit
        )
    return dict(rows=rows, sender=sender, native_available=available, vendor_complete=bool(row))


def _retry(
    req: Messages, event_id: str, sender: bool, audience: dict[str, str], args: Data
) -> Data:
    """Authorize an explicit additional notice for an unsuccessfully notified copy."""
    if not sender or not args.get("actor_ids"):
        raise ProviderError("permission_denied", 403)
    rows = []
    with req.db:
        for actor in args["actor_ids"]:
            if actor not in audience:
                raise ProviderError("invalid_recipient", 422)
            target = _copy(group_scope(req.binding), actor, audience[actor])
            entry = req.store.one("SELECT * FROM inbox WHERE scope=? AND event=?", target, event_id)
            if not entry:
                raise ProviderError("inbox_retry_conflict", 409)
            if not entry["acknowledged"]:
                attempt = req.store.one(
                    "SELECT n.outcome FROM notices n JOIN coverage c ON n.seq=c.notice WHERE n.scope=? AND c.inbox_seq=? ORDER BY n.seq DESC LIMIT 1",
                    target,
                    entry["seq"],
                )
                if not attempt or attempt["outcome"] == "accepted":
                    raise ProviderError("inbox_retry_conflict", 409)
                if attempt["outcome"] in {"started", "uncertain"} and not args.get(
                    "allow_uncertain_retry"
                ):
                    raise ProviderError("uncertain_retry_requires_confirmation", 409)
                req.db.execute(
                    "UPDATE registrations SET retry=1,revision=revision+1 WHERE scope=?", (target,)
                )
            rows.append(
                dict(
                    actor_id=actor,
                    actor_generation=audience[actor],
                    event_id=event_id,
                    state="read" if entry["acknowledged"] else "pending",
                )
            )
    return dict(deliveries=rows)
