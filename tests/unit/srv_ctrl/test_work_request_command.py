"""Protect scoped work request route and proof selection against implicit retries."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.errors import GatewayHttpError
from houmao.srv_ctrl.commands.agents import request
from houmao.srv_ctrl.commands.main import cli


def test_signed_refusal_never_retries_as_anonymous_or_on_another_route(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Select one source and report its refusal without constructing another client."""

    endpoint = Mock()
    endpoint.signed_client.return_value.create_request.side_effect = GatewayHttpError(
        method="POST", url="", status_code=403, detail="Denied"
    )
    select = Mock(return_value=tmp_path / "fixture-signer")
    unsigned_client = Mock()
    detached_submission = Mock()
    monkeypatch.setattr(request, "_verified_endpoint", lambda *_args: endpoint)
    monkeypatch.setattr(request, "_select_signer", select)
    monkeypatch.setattr(request, "GatewayClient", unsigned_client)
    monkeypatch.setattr(request, "_submit_passive_request", detached_submission)

    result = CliRunner().invoke(
        cli,
        [
            "agents",
            "single",
            "--agent-id",
            "bob",
            "work",
            "submit",
            "--text",
            "/new",
            "--source-agent-id",
            "alice",
        ],
    )

    assert result.exit_code == 1
    assert "403" in result.output
    select.assert_called_once_with("alice", False)
    endpoint.signed_client.assert_called_once_with(select.return_value)
    payload = endpoint.signed_client.return_value.create_request.call_args.args[0]
    assert payload.model_dump(mode="json") == {
        "schema_version": 1,
        "kind": "submit_work_request",
        "payload": {"text": "/new"},
    }
    unsigned_client.assert_not_called()
    detached_submission.assert_not_called()


def test_work_submit_forwards_to_only_the_selected_passive_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the target, caller, and typed receipt from the selected gateway proxy."""

    from houmao.agents.realm_controller.gateway_models import GatewayAcceptedRequestV1

    proxy = Mock(
        return_value=GatewayAcceptedRequestV1(
            request_id="work-42",
            request_kind="submit_work_request",
            state="accepted",
            accepted_at_utc="now",
            queue_depth=1,
            managed_agent_instance_epoch=1,
        )
    )
    direct = Mock()
    monkeypatch.setattr(request, "_submit_passive_request", proxy)
    monkeypatch.setattr(request, "_verified_endpoint", direct)
    result = CliRunner().invoke(
        cli,
        [
            "--print-json",
            "agents",
            "single",
            "--agent-id",
            "bob",
            "work",
            "submit",
            "--text",
            "Review PR 42",
            "--passive-url",
            "http://127.0.0.1:9891",
            "--unsigned",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "work-42" in result.stdout
    proxy.assert_called_once()
    assert proxy.call_args.kwargs["signer"] is None
    direct.assert_not_called()
