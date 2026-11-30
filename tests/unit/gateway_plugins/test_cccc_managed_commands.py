"""Exercise CCCC's installed command declarations through the actual manager parser and client."""

from contextlib import nullcontext
from email.message import Message
from hashlib import md5
from http.client import IncompleteRead
from importlib import import_module
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import click
from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.gateway_client import GatewayClient
from houmao.srv_ctrl.commands.agents import plugin_commands
from houmao.srv_ctrl.commands.main import cli


@pytest.fixture
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Load optional metadata in the actual CLI and supply two independently scoped endpoints."""

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src")
    )
    contribution = import_module("houmao_cccc.managed").commands
    inventory = SimpleNamespace(contributions={"cccc": contribution})
    monkeypatch.setattr(plugin_commands, "installed_commands", lambda _: inventory)
    scope = click.Group("self")
    plugin_commands.install_managed_commands(scope)
    monkeypatch.setitem(cli.commands["agents"].commands, "self", scope)
    manifest = SimpleNamespace(
        agent_id="host",
        path=tmp_path / "manifest.json",
        record=SimpleNamespace(generation_id="g1"),
        payload=SimpleNamespace(gateway_mode="managed"),
    )
    monkeypatch.setattr(plugin_commands, "resolve_self_manifest", lambda: manifest)
    client = GatewayClient(base_url="http://127.0.0.1:1234", request_proof=lambda *_: {})
    journal = tmp_path / "managed-operations/operations.sqlite3"
    intents: list[tuple] = []

    def capabilities(*, operation_id, instance, **_):
        """Confirm intent durability at the first capability request for every send."""
        if operation_id == "chat.send":
            with sqlite3.connect(journal) as db:
                intents.append(
                    db.execute(
                        "SELECT id, owner, generation, fingerprint FROM operations ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()
                )
        rows = [
            SimpleNamespace(
                operation_id=operation_id,
                instance=name,
                binding_id=name + "-binding",
                readiness="ready",
                command="houmao-mgr agents self chat --instance "
                + name
                + " "
                + operation_id.split(".")[1],
            )
            for name in ("left", "right")
            if instance in (None, name)
        ]
        return SimpleNamespace(operations=rows, next_cursor=None)

    def request(method, path, *, body=None):
        """Return optional provider extras to exercise projection at the real CLI boundary."""
        if method == "POST":
            return {
                "status": "stored",
                "handle": "msg_right.event",
                "operation_id": body["operation_id"],
                "native": {"text": "private-marker"},
            }
        return {"status": "read", "handle": "msg_right.event", "body": "private-marker"}

    monkeypatch.setattr(client, "capabilities", Mock(side_effect=capabilities))
    monkeypatch.setattr(client, "request_plugin_json", Mock(side_effect=request))
    monkeypatch.setattr(
        plugin_commands, "_require_live_gateway_client_for_controller", lambda _: client
    )
    runner = CliRunner()
    return SimpleNamespace(
        client=client,
        intents=intents,
        run=lambda *cmd, style="--print-json": runner.invoke(
            cli, [style, "agents", "self", "chat", *cmd]
        ),
    )


def test_instance_selection_and_durable_intents(manager):
    """Resolve handle instances implicitly and journal independent intentional writes first."""

    args = ["send", "--to", "receiver", "--text", "private-marker"]
    refused = manager.run(*args)
    assert not refused.stdout and refused.exit_code == 1
    diagnostic = json.loads(refused.stderr)["error"]
    assert diagnostic["code"] == "instance_selector_required" and len(diagnostic["choices"]) == 2
    assert "private-marker" not in refused.stderr
    manager.client.request_plugin_json.assert_not_called()
    receipts = []
    for _ in range(2):
        stored = manager.run("--instance", "right", *args)
        assert stored.exit_code == 0, stored.exception
        receipt = json.loads(stored.stdout)
        assert receipt["status"] == "stored" and "private-marker" not in stored.stdout
        receipts.append(receipt["operation_id"])
    assert receipts[0] != receipts[1]
    assert [intent[0] for intent in manager.intents[1:]] == receipts
    assert all(row[1:3] == ("host", "g1") for row in manager.intents)
    assert len({row[3] for row in manager.intents}) == 1
    marked = manager.run("mark-read", "msg_right.event")
    assert marked.exit_code == 0 and "private-marker" not in marked.stdout
    assert manager.client.request_plugin_json.call_args.args == (
        "PUT",
        "/v1/plugins/right/chat/messages/msg_right.event/read",
    )
    calls = manager.client.capabilities.call_count
    mismatch = manager.run("--instance", "left", "mark-read", "msg_right.event")
    assert json.loads(mismatch.stderr)["error"]["code"] == "handle_instance_mismatch"
    pull = manager.run("pull", "--to", "private-marker")
    assert (
        pull.exit_code == 2 and "chat inbox" in pull.stderr and "private-marker" not in pull.stderr
    )
    assert manager.client.capabilities.call_count == calls


@pytest.mark.parametrize("style", ["--print-plain", "--print-fancy", "--print-json"])
def test_interrupted_body_never_reaches_manager_stdout(manager, monkeypatch, style):
    """Interrupt the actual client's second read after private bytes have been staged."""

    handle = "msg_right.event"
    body = ("prefix" * 10 + "private-marker").encode()
    headers = Message()
    headers["Content-Type"] = "text/plain; charset=utf-8"
    headers["Content-Length"] = str(len(body) + 1)
    headers["X-Houmao-Body-MD5"] = md5(body + b"!", usedforsecurity=False).hexdigest()
    headers["X-Houmao-Message-Handle"] = handle
    response = SimpleNamespace(
        headers=headers, read=Mock(side_effect=[body, IncompleteRead(b"", 1)])
    )
    monkeypatch.setattr(manager.client.m_opener, "open", Mock(return_value=nullcontext(response)))
    result = manager.run("get-body", handle, style=style)
    assert result.exit_code != 0 and not result.stdout and "private-marker" not in result.stderr
    assert response.read.call_count == 2


@pytest.mark.parametrize("style", ["--print-json", "--print-plain", "--print-fancy"])
def test_manager_corrects_send_options_before_io(manager, style, capsys):
    """Use the executable parser and check the safe correction before any capability probe."""

    from houmao.srv_ctrl.commands.main import main

    for flag, correction in [
        ("--mode", "--request-reply"),
        ("--group", "--instance"),
        ("--connection-token", "--instance"),
    ]:
        assert (
            main(
                [
                    style,
                    "agents",
                    "self",
                    "chat",
                    "send",
                    "--text",
                    "private-body",
                    "--to",
                    "private-peer",
                    flag,
                    "private-value",
                ]
            )
            == 2
        )
        captured = capsys.readouterr()
        assert not captured.out and "private-" not in captured.err
        assert correction in captured.err and "chat send --help" in captured.err
        if style == "--print-json":
            error = json.loads(captured.err)["error"]
            assert (error["operation"], error["parameter"], error["dispatch_outcome"]) == (
                "chat.send",
                flag,
                "not_sent",
            )
    manager.client.capabilities.assert_not_called()
    manager.client.request_plugin_json.assert_not_called()


def test_lost_reply_advises_one_original_read_only_lookup(manager, monkeypatch):
    """Follow the returned command and fence it to the original generation and registration."""

    from houmao.agents.realm_controller.errors import GatewayHttpError

    calls = []

    def transport(method, path, *, body=None):
        """Simulate a committed reply with a lost response."""
        calls.append((method, path, body))
        if method == "POST":
            raise GatewayHttpError(method=method, url="private-origin", detail="private-response")
        return {
            "operation_id": calls[0][2]["operation_id"],
            "status": "stored",
            "handle": "msg_right.event",
        }

    manager.client.request_plugin_json.side_effect = transport
    result = manager.run("reply", "msg_right.event", "--text", "private-body")
    assert result.exit_code and not result.stdout and "private-" not in result.stderr
    failure = json.loads(result.stderr)["error"]
    operation_id = calls[0][2]["operation_id"]
    assert failure["dispatch_outcome"] == "unknown" and failure["operation_id"] == operation_id
    advice = failure["recovery"]["command"]
    assert advice == "houmao-mgr agents self operations reconcile " + operation_id
    runner = CliRunner()
    reconcile = ["--print-json", *advice.split()[1:]]
    check = runner.invoke(cli, reconcile)
    assert check.exit_code == 0, check.output
    assert json.loads(check.stdout)["status"] == "stored"
    assert [(m, p) for m, p, _ in calls] == [
        ("POST", "/v1/plugins/right/chat/messages/msg_right.event/replies"),
        ("GET", "/v1/plugins/right/chat/operations/" + operation_id),
    ]
    original = plugin_commands.resolve_self_manifest()
    original.record.generation_id = "g2"
    assert json.loads(runner.invoke(cli, reconcile).stdout)["status"] == "unknown"
    assert len(calls) == 2


@pytest.mark.parametrize("style", ["--print-plain", "--print-fancy", "--print-json"])
def test_text_body_invalid_utf8_with_matching_checksum_has_empty_stdout(
    manager, monkeypatch, style
):
    """A valid content digest still requires a complete UTF-8 representation."""
    handle = "msg_right.event"
    body = b"private-body\xf0\x9f"
    headers = Message()
    headers["Content-Type"] = "text/plain; charset=utf-8"
    headers["Content-Length"] = str(len(body))
    headers["X-Houmao-Body-MD5"] = md5(body, usedforsecurity=False).hexdigest()
    headers["X-Houmao-Message-Handle"] = handle
    response = SimpleNamespace(headers=headers, read=Mock(side_effect=[body, b""]))
    monkeypatch.setattr(manager.client.m_opener, "open", Mock(return_value=nullcontext(response)))
    result = manager.run("get-body", handle, style=style)
    assert result.exit_code and not result.stdout and "private-" not in result.stderr
