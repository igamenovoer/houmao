"""Check that offline command descriptions, handler permissions, and discovery agree."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter
import pytest
from pydantic import BaseModel

from houmao.agents.realm_controller.gateway_plugin_routes import (
    PluginRouteError,
    validate_command_inputs,
)
from houmao.agents.realm_controller.gateway_service import GatewayServiceRuntime
from houmao.gateway._access_storage import GatewayAccessError
from houmao.gateway.access_models import GatewayOwner, GatewayTarget
from houmao.gateway.agent_commands import core_commands
from houmao.gateway.authorization_models import (
    AuthorizationActor,
    AuthorizationDecision,
    Permission,
)
from houmao.gateway.operations import CORE_OPERATIONS
from houmao.gateway.plugins.commands import (
    CommandConflict,
    CommandInput,
    ManagedCommand,
    validate_command_set,
)
from houmao.gateway.plugins.models import PluginStatus


class Write(BaseModel):
    """Exact provider input required by a synthetic installed wheel."""

    text: str


def _description() -> ManagedCommand:
    """Create the static description without opening the test provider."""
    return ManagedCommand(
        operation_id="demo.write",
        command=("demo", "write"),
        method="POST",
        path="/write",
        effects=("plugin.demo.write",),
        parameters=(CommandInput(name="text", required=True, help="Message."),),
        help="Write a message.",
        recovery="Inspect the original operation.",
    )


@pytest.mark.parametrize("duplicate", ["operation_id", "command", "path"])
def test_duplicates_refuse_registration(duplicate: str) -> None:
    op = _description()
    values = {"operation_id": "demo.other", "command": ("demo", "other"), "path": "/other"}
    values[duplicate] = getattr(op, duplicate)
    with pytest.raises(CommandConflict):
        validate_command_set((op, op.model_copy(update=values)))


def test_described_inputs_must_match_handler() -> None:
    router = APIRouter()

    @router.post("/write")
    def write(body: Write) -> None:
        raise AssertionError("Discovery invoked a handler")

    op = _description()
    validate_command_inputs(router, op)
    with pytest.raises(PluginRouteError, match="inputs"):
        validate_command_inputs(router, op.model_copy(update={"parameters": ()}))
    core = core_commands()
    for row in core:
        if row.path:
            route = CORE_OPERATIONS[row.method, row.path]
            if route.permission:
                assert route.permission.action in row.effects
            assert row.permission_selector == route.selector
    prompt = next(row for row in core if row.operation_id == "control.prompt")
    assert {"agent.command.invoke", "native.model.override"} <= set(prompt.conditional_effects)
    assert {"chat_session_mode", "reasoning_level", "text"} <= {p.name for p in prompt.parameters}


@pytest.mark.parametrize(
    ("allowed", "expected"),
    [(set(), set()), ({"first"}, {"first"}), ({"first", "second"}, {"first", "second"})],
)
def test_capabilities_filter_instances_without_activation(
    tmp_path: Path, allowed: set[str], expected: set[str]
) -> None:
    op = _description()
    target = GatewayTarget(owner=GatewayOwner(agent_id="a", context_id="host"), incarnation="g")
    grant = AuthorizationDecision(
        actor=AuthorizationActor(kind="anonymous"),
        target=target,
        listener_id="listener",
        permissions=(Permission(resource="agent", action="agent.capabilities.read"),),
        basis="open",
        policy_id="policy",
        policy_revision=1,
        open_epoch=2,
    )
    statuses = [
        PluginStatus(
            instance_id="first",
            implementation="demo",
            connection="connected",
            lifecycle="running",
            binding_id="binding1",
        ),
        PluginStatus(
            instance_id="second",
            implementation="demo",
            connection="disconnected",
            lifecycle="running",
            binding_id="binding2",
        ),
        PluginStatus(
            instance_id="broken",
            implementation="demo",
            lifecycle="failed",
            error_code="incompatible_wheel",
        ),
    ]

    def authorize(actor, permissions):
        if all(
            p.resource.split(":")[1:2] in ([item] for item in allowed | {"broken"})
            for p in permissions
        ):
            return grant
        raise GatewayAccessError(403, "insufficient_authority")

    host = SimpleNamespace(
        status=lambda: statuses,
        instance_resource=lambda name: "plugin:" + name,
        m_managed_commands={name: (op,) for name in ("first", "second")},
    )
    fences = []
    service = SimpleNamespace(
        _require_access_policy=lambda: SimpleNamespace(authorize=authorize),
        fence_access=fences.append,
        m_plugin_host=host,
        m_capability_secret=b"secret",
        m_paths=SimpleNamespace(state_path=tmp_path / "status"),
        _load_mailbox_config=lambda **_: SimpleNamespace(binding_id="mail"),
        _resolve_qualified_file_mounts=lambda: (),
    )

    def page(cursor=None, limit=100):
        return GatewayServiceRuntime.capabilities(service, grant, limit=limit, cursor=cursor)

    complete = page()
    assert {
        row.instance for row in complete.operations if row.operation_id == op.operation_id
    } == expected
    by_name = {row.instance: row for row in complete.operations}
    assert by_name["broken"].readiness == "unsupported"
    if "second" in expected:
        assert by_name["second"].readiness == "disconnected"
        first = page(limit=1)
        assert (
            first.next_cursor
            and page(cursor=first.next_cursor, limit=1).operations != first.operations
        )
        with pytest.raises(GatewayAccessError):
            page(cursor=first.next_cursor, limit=2)
    assert fences and all(f == grant for f in fences)

    def stale(_grant):
        raise GatewayAccessError(409, "generation_changed")

    service.fence_access = stale
    with pytest.raises(GatewayAccessError):
        page()


def test_incompatible_installed_commands_leave_unrelated_wheel_available(monkeypatch) -> None:
    """A leaf cannot shadow another wheel's group or a core-only command."""
    from houmao.gateway.plugins import commands

    def entry(name: str, path: tuple[str, ...]):
        """Represent the static metadata supplied by one independent wheel."""
        operation = _description().model_copy(
            update={
                "operation_id": name + ".write",
                "command": path,
                "effects": ("plugin." + name + ".write",),
            }
        )
        contribution = commands.CommandContribution(implementation=name, operations=(operation,))
        return SimpleNamespace(name=name, load=lambda: contribution)

    entries = [
        entry("short", ("demo", "inspect")),
        entry("nested", ("demo", "inspect", "one")),
        entry("shadow", ("home", "write")),
        entry("valid", ("other", "write")),
    ]
    monkeypatch.setattr(commands, "entry_points", lambda **_: entries)
    installed = commands.installed_commands()
    assert set(installed.contributions) == {"valid"}
    assert installed.errors == dict.fromkeys(("short", "nested", "shadow"), "command_conflict")
