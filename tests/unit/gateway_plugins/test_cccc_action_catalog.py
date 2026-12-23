"""Enforce one action catalog for enrollment, RPC, and stream authorization."""

from dataclasses import replace

import pytest

from houmao_cccc.service_config import AuthenticatedClient, Binding
from houmao_cccc.service_protocol import actions_for, allowed


def test_client_type_catalog() -> None:
    """Keep managed notices, standalone handles, and recovery grants scoped."""
    binding = Binding(
        binding_id="binding",
        agent_id="owner",
        group_id="group",
        group_generation="g1",
        actor_id="actor",
        actor_generation="a1",
    )
    all_actions = tuple(
        set().union(*(actions_for(t) for t in ("managed", "standalone", "operator")))
    )
    client = AuthenticatedClient("client", "principal", "managed", binding, all_actions)
    for kind in ("managed", "standalone", "operator"):
        current = replace(client, client_type=kind)
        assert all(
            allowed(current, action) == (action in actions_for(kind)) for action in all_actions
        )
        assert {
            "binding",
            "capabilities",
            "chat.send",
            "mail.read",
            "progress.inspect",
        } <= actions_for(kind)
        assert ("lease.stream" in actions_for(kind)) == (kind == "managed")
        assert ("chat.notice.start" in actions_for(kind)) == (kind == "managed")
        assert ("progress.observations" in actions_for(kind)) == (kind == "managed")
        assert ("chat.handle" in actions_for(kind)) == (kind == "standalone")
        assert ("mail.recover" in actions_for(kind)) == (kind == "operator")
    assert not allowed(replace(client, actions=()), "chat.send")
    assert not allowed(replace(client, actions=("daemon.run",)), "daemon.run")
    with pytest.raises(ValueError):
        actions_for("invalid")
