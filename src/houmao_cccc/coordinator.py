"""Authenticated Houmao operations over one private, unmodified CCCC daemon."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
import sqlite3
import time

from houmao_cccc.client import ProviderError, RECEIVER_PROTOCOL_VERSION
from houmao_cccc.native import NativeDaemon
from houmao_cccc.service_config import AuthenticatedClient, Binding, ServiceConfig, canonical
from houmao_cccc.service_delivery import Lease, delivery, mail_offer, notice, settle_mail
from houmao_cccc.service_mail import mail, peek
from houmao_cccc.service_messages import Data, Messages, generation
from houmao_cccc.service_protocol import LEASE_SECONDS, allowed, capabilities, invalid, validate
from houmao_cccc.service_store import ServiceStore, registration


class Coordinator:
    """Serialize registration-specific decisions and supervise native observations."""

    def __init__(self, config: ServiceConfig) -> None:
        """Select one operator-pinned native installation."""
        self.m_config: ServiceConfig = config
        self.m_native: NativeDaemon = NativeDaemon(config.cccc_home)
        self.m_store: ServiceStore | None = None
        self.m_locks: dict[str, asyncio.Lock] = {}
        self.m_leases: dict[str, Lease] = {}
        self.m_signals: dict[str, asyncio.Event] = {}

    @property
    def store(self) -> ServiceStore:
        """Return the live durable installation authority."""
        if self.m_store is None:
            raise ProviderError("service_unavailable", 503)
        return self.m_store

    def binding_lock(self, binding: Binding) -> asyncio.Lock:
        """Order access changes and native handoff for one registration."""
        return self.m_locks.setdefault(registration(binding), asyncio.Lock())

    def activate(self, binding: Binding) -> None:
        """Publish runtime resources after the binding transaction commits."""
        self.binding_lock(binding)
        self.m_signals.setdefault(registration(binding), asyncio.Event())

    async def resolve_binding(self, value: Data) -> Binding:
        """Resolve the native generations needed to select a registration lock."""
        required = {"binding_id", "agent_id", "group_id", "actor_id"}
        if not required <= value.keys() or value.keys() - (
            required | {"group_generation", "actor_generation"}
        ):
            raise invalid()
        if value["actor_id"] == "user" or any(
            not isinstance(v, str)
            or not 1 <= len(v) <= 256
            or not v.isprintable()
            or v != v.strip()
            for v in value.values()
        ):
            raise invalid()
        group = (await self.m_native.call("group_show", {"group_id": value["group_id"]}))["group"]
        actors = (
            await self.m_native.call("actor_list", {"group_id": value["group_id"], "by": "user"})
        )["actors"]
        actor = next((a for a in actors if a.get("id") == value["actor_id"]), None)
        if actor is None:
            raise ProviderError("stale_binding", 409)
        resolved = {
            **value,
            "group_generation": group["generation"],
            "actor_generation": generation(actor),
        }
        for name in ("group_generation", "actor_generation"):
            if name in value and value[name] != resolved[name]:
                raise ProviderError("stale_binding", 409)
        return Binding.model_validate(resolved)

    async def binding_boundary(self, binding: Binding) -> str:
        """Verify under the registration lock and capture only a new inbox boundary."""
        await self.m_native.verify(
            binding.group_id, binding.group_generation, binding.actor_id, binding.actor_generation
        )
        existing = self.store.one(
            "SELECT owner,anchor FROM registrations WHERE scope=?", registration(binding)
        )
        if existing:
            if existing["owner"] != binding.agent_id:
                raise ProviderError("stale_binding", 409)
            return str(existing["anchor"])
        latest = await self.m_native.call(
            "ledger_search", {"group_id": binding.group_id, "kind": "all", "limit": 1}
        )
        if not latest.get("events"):
            raise ProviderError("receiver_incompatible")
        await self.m_native.verify(
            binding.group_id, binding.group_generation, binding.actor_id, binding.actor_generation
        )
        anchor = latest["events"][-1]["id"]
        if not isinstance(anchor, str) or not anchor:
            raise ProviderError("receiver_incompatible")
        return anchor

    async def start(self) -> None:
        """Restore each active registration without resetting its boundary."""
        if self.m_store is not None:
            return
        self.m_store = ServiceStore(self.m_config)
        try:
            for binding in self.store.bindings():
                self.activate(binding)
                client = AuthenticatedClient("", "", "operator", binding, ())
                req = Messages(self.store, self.m_native, client)
                try:
                    await req.verify()
                    if (
                        self.store.one("SELECT owner FROM registrations WHERE scope=?", req.scope)
                        is None
                    ):
                        raise ProviderError("recovery_required", 503)
                except ProviderError:
                    continue
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        """Retire all in-memory leases, preserving uncertain starts."""
        self.m_leases.clear()
        self.m_locks.clear()
        self.m_signals.clear()
        if self.m_store:
            self.m_store.close()
            self.m_store = None

    async def revoke(self, enrollment_id: str) -> None:
        """Retire all leases held by a removed or replaced credential."""
        for scope, lease in list(self.m_leases.items()):
            if lease.enrollment == enrollment_id:
                self._retire(scope)

    def _retire(self, scope: str) -> None:
        """Fence a prior managed session before a new acquisition."""
        self.m_leases.pop(scope, None)
        assert self.m_store is not None
        with self.m_store.db as db:
            db.execute(
                "UPDATE notices SET outcome='uncertain' WHERE scope=? AND outcome='started'",
                (scope,),
            )
            db.execute(
                "UPDATE mail_notices SET outcome='uncertain' WHERE scope=? AND outcome='started'",
                (scope,),
            )
        self.m_signals[scope].set()

    def _lease(self, req: Messages, args: Data) -> Lease:
        """Resolve a currently valid managed notice lease."""
        lease = self.m_leases.get(req.scope)
        if lease is None:
            raise ProviderError("stale_lease", 409)
        lease.check(req, args)
        return lease

    async def _control(self, req: Messages, op: str, args: Data) -> Data:
        """Keep lease control separate from ordinary operations."""
        if op == "lease.acquire":
            if (
                args.get("transport") not in ("pull", "push")
                or args.get("receiver") != "gateway"
                or args.get("chat_contract") != "inbox_notices_v1"
                or not args.get("binding_tag")
            ):
                raise invalid()
            if args["transport"] == "push" and not allowed(req.client, "lease.stream"):
                raise ProviderError("unsupported_transport", 422)
            old = self.m_leases.get(req.scope)
            if old and old.deadline > time.monotonic():
                raise ProviderError("receiver_lease_conflict", 409)
            self._retire(req.scope)
            with req.db:
                req.db.execute("UPDATE registrations SET epoch=epoch+1 WHERE scope=?", (req.scope,))
            lease = Lease(
                req.client.enrollment_id,
                req.store.state(req.scope)["epoch"],
                args["transport"],
                args["binding_tag"],
            )
            self.m_leases[req.scope] = lease
            return lease.public()
        lease = self._lease(req, args)
        if op == "lease.renew":
            lease.deadline = time.monotonic() + LEASE_SECONDS
            return lease.public()
        if op == "lease.release":
            self._retire(req.scope)
            return {"released": True}
        if op == "lease.notice.next":
            return {"offer": await mail_offer(req, lease)}
        if op == "lease.outcome":
            return settle_mail(req, lease, args)
        return notice(req, lease, op, args)

    async def request(self, client: AuthenticatedClient, operation: str, args: Data) -> Data:
        """Dispatch a validated operation without forwarding arbitrary RPC arguments."""
        validate(client, operation, args)
        scope = registration(client.binding)
        if self.m_store is None or scope not in self.m_locks:
            raise ProviderError("service_unavailable")
        req = Messages(self.m_store, self.m_native, client)
        async with self.m_locks[scope]:
            try:
                req.store.check_client(client)
                group = await req.verify()
                req.store.state(scope)
                if (
                    operation.startswith(("chat.notice.", "lease."))
                    and operation != "lease.release"
                    and group.get("state") != "active"
                ):
                    self._retire(scope)
                    raise ProviderError("group_inactive", 409)
                return await self._route(req, operation, args)
            except ProviderError as exc:
                if exc.code in {"unsafe_actor", "stale_binding", "actor_generation_mismatch"}:
                    self._retire(scope)
                raise
            except (KeyError, TypeError, ValueError, sqlite3.Error):
                raise ProviderError("receiver_incompatible") from None

    async def _route(self, req: Messages, op: str, args: Data) -> Data:
        """Authorize visibility and use only native operations owned by this service."""
        if op == "binding":
            return {"protocol_version": RECEIVER_PROTOCOL_VERSION, **req.binding.model_dump()}
        if op == "capabilities":
            ping = await req.call("ping")
            if ping.get("ipc_v") != 1:
                raise ProviderError("receiver_incompatible")
            # Stock IPC advertises an ABI and event streaming. It does not expose
            # a mutation probe for inbox_read. Honor an explicit capability override.
            features = ping.get("capabilities", {})
            supported = (
                features.get("inbox_read", ping.get("compatibility") == "cccc-rust-daemon-v2")
                is True
            )
            try:
                await peek(req, 1)
            except ProviderError:
                supported = False
            return capabilities(req.client, features.get("events_stream") is True, supported)
        if op == "members":
            return {
                "members": [
                    {k: a[k] for k in ("id", "title", "role", "enabled") if k in a}
                    for a in (await req.members()).values()
                ]
            }
        if op in {"chat.send", "chat.reply", "mail.send", "mail.reply"}:
            result = await req.send(op, args)
            for signal in self.m_signals.values():
                signal.set()
            return result
        if op == "chat.reconcile":
            return await req.reconcile(args["operation_id"])
        if op in {"chat.history", "mail.history"}:
            return await req.history(args, mail=op == "mail.history")
        if op in {"chat.handle", "mail.handle"}:
            if ("event_id" in args) == ("handle" in args):
                raise invalid()
            if "handle" in args:
                return {"event_id": req.store.resolve(req.client, op, args["handle"])}
            await req.exact(args["event_id"], mail=op == "mail.handle")
            return {"handle": req.store.issue(req.client, op, args["event_id"])}
        if op.startswith("mail."):
            return await mail(req, op, args)
        if op.startswith(("chat.inbox.", "chat.notice.")) or op in {
            "lease.notice.next",
            "progress.observations",
            "progress.status",
            "chat.deliveries",
        }:
            await req.sync()
        if op.startswith(("lease.", "chat.notice.")):
            return await self._control(req, op, args)
        if op == "chat.inbox.status":
            if "lease_id" in args or "lease_generation" in args:
                self._lease(req, args)
            return req.snapshot()
        if op == "chat.inbox.list":
            return await req.inbox(args)
        if op == "chat.inbox.details":
            return await req.details(args)
        if op == "chat.inbox.ack":
            result = await req.acknowledge(args)
            self.m_signals[req.scope].set()
            return result
        if op == "progress.observations" and args["evidence_kind"] == "harness_observed":
            self._lease(req, args)
        if op in {"progress.status", "progress.observations", "chat.retry", "chat.deliveries"}:
            return await delivery(req, op, args)
        raise invalid()

    async def offers(self, client: AuthenticatedClient, query: Data) -> AsyncIterator[Data]:
        """Observe private daemon hints with periodic catch-up and finite stream credit."""
        if not allowed(client, "lease.stream") or self.m_store is None:
            raise ProviderError("permission_denied", 403)
        try:
            if query.keys() - {
                "lease_id",
                "lease_generation",
                "kind",
                "limit",
                "max_bytes",
                "after_sequence",
            }:
                raise invalid()
            remaining = int(query["max_bytes"])
            if not 1 <= remaining <= 262144:
                raise invalid()
            kind = query["kind"]
            limit = int(query["limit"])
            mark = int(query.get("after_sequence", 0))
            args = {
                "lease_id": query["lease_id"],
                "lease_generation": int(query["lease_generation"]),
            }
            if not 1 <= limit <= 64 or kind not in ("chat_notice", "mail_notice") or mark < 0:
                raise invalid()
        except (TypeError, KeyError, ValueError):
            raise invalid() from None
        req = Messages(self.m_store, self.m_native, client)
        if self._lease(req, args).transport != "push":
            raise ProviderError("unsupported_transport", 409)
        signal = self.m_signals[req.scope]
        async with aclosing(self.m_native.events(req.group, req.actor)) as events:

            async def watch() -> None:
                """Wake the projection without trusting arbitrary event contents."""
                async for _ in events:
                    signal.set()

            task = asyncio.create_task(watch())
            try:
                for _ in range(40):
                    signal.clear()
                    if task.done():
                        task.result()
                        raise ProviderError("receiver_unavailable", 503, True)
                    if self._lease(req, args).transport != "push":
                        raise ProviderError("unsupported_transport", 409)
                    offer: Data | None = None
                    if kind == "chat_notice":
                        status = await self.request(client, "chat.inbox.status", args)
                        if status["revision"] > mark:
                            mark = status["revision"]
                            offer = {
                                **status,
                                "kind": kind,
                                "group_id": req.group,
                                "actor_id": req.actor,
                                "actor_generation": req.binding.actor_generation,
                                "sequence": mark,
                                "lease_generation": args["lease_generation"],
                            }
                    else:
                        offer = (await self.request(client, "lease.notice.next", args))["offer"]
                    if offer is not None:
                        remaining -= len(canonical({"kind": "offer", "offer": offer})) + 1
                        if remaining < 0:
                            raise ProviderError("provider_response_limit", 422)
                        yield offer
                        limit -= 1
                        if limit == 0:
                            break
                    try:
                        await asyncio.wait_for(signal.wait(), timeout=1)
                    except TimeoutError:
                        pass
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
