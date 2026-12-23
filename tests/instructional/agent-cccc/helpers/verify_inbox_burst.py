"""Verify explicit managed inbox reads during work and a single idle notice."""

from __future__ import annotations
from houmao.agents.realm_controller.gateway_models import GatewayPromptControlRequestV1
import json
from pathlib import Path
import shlex
import sqlite3
import sys
from cccc_lab import native_tool_calls, native_user_messages, session_files


def _reader_succeeded(journal: Path, script: Path) -> bool:
    """Match the selected foreground shell invocation to a successful native result."""

    return any(
        successful
        and name in {"bash", "shell", "exec_command", "terminal"}
        and str(script) in json.dumps(arguments)
        for _, name, arguments, successful in native_tool_calls(journal)
    )


_READER = """\
import json
from pathlib import Path
import subprocess
import sys
import time

def chat(*args):
    result=subprocess.check_output([sys.argv[1],"--print-json","agents","self","chat","--instance","cccc",*args])
    return json.loads(result)

Path("ready").touch()
deadline=time.monotonic()+120
while not Path("read-now").exists():
    if time.monotonic()>deadline:
        raise TimeoutError()
    time.sleep(0.1)
page=chat("inbox","--limit","3")
assert len(page["messages"])==3 and page["next_cursor"]
for row in page["messages"]:
    handle=row["handle"]
    result=chat("get-body",handle)
    assert result["body"].startswith("STOCK-BUSY-")
    assert chat("mark-read",handle)["status"]=="read"
Path("read-ok").touch()
while not Path("finish").exists():
    if time.monotonic()>deadline:
        raise TimeoutError()
    time.sleep(0.1)
print("Foreground read completed")
"""


def main() -> None:
    """Exercise the isolated sender, paused subscription and a busy real Kimi receiver."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    from scripts.qualification.cccc.real_agents import live_team, parser, _wait

    args = parser().parse_args()
    if args.client != "kimi":
        raise ValueError("This journal verifier requires Kimi")
    role = "Run the requested script directly in your starting workspace. On a count notice, finish without another tool call."
    prefix = "/v1/plugins/cccc"
    with live_team(args, ["sender", "receiver"], role) as team:
        sender, receiver = team.clients
        run = team.paths[1]
        work = run / "workdir"
        reader = work / "read_burst.py"
        reader.write_text(_READER)

        def binding():
            """Observe only the current managed binding."""
            return receiver.request_plugin_json("GET", prefix + "/binding")

        def connection(action):
            """Retire or acquire only this test registration's notice lease."""
            receiver.request_plugin_json(
                "POST",
                prefix + "/connection/" + action,
                body={"expected_binding_id": binding()["binding_id"]},
            )

        def send(index):
            """Submit one new event under the verified test sender."""
            return sender.request_plugin_json(
                "POST",
                prefix + "/chat/messages",
                body={
                    "operation_id": f"burst-{index}",
                    "to": ["receiver"],
                    "text": f"STOCK-BUSY-{index}",
                },
            )

        def counts():
            """Observe scoped durable state without triggering intake."""
            with sqlite3.connect(
                f"file:{args.run_root}/state/coordination.sqlite3?mode=ro", uri=True
            ) as db:
                return db.execute(
                    "SELECT count(*), coalesce(sum(acknowledged),0),(SELECT count(*) FROM notices) FROM inbox"
                ).fetchone()

        receiver.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="Run this foreground command with a shell tool, allow 140 seconds, then finish. "
                + shlex.join([sys.executable, str(reader), str(team.cli)])
            )
        )
        try:
            _wait(lambda: (work / "ready").exists(), args.timeout, "No foreground reader")
            connection("disconnect")
            sent = [send(0)]
            connection("connect")
            _wait(lambda: binding()["connection"] == "connected", 60, "Failed to reconnect")
            sent.extend(send(i) for i in range(1, 6))
            _wait(lambda: counts()[0] == 6, 30, "Failed to catch up")
            (work / "read-now").touch()
            _wait(lambda: (work / "read-ok").exists(), 60, "Read did not finish")
            assert counts() == (6, 3, 0), counts()
            assert receiver.status().active_execution == "running"
        finally:
            (work / "finish").touch()
        _wait(lambda: counts()[2] == 1, 60, "No idle notice")
        journal = session_files(run, main_only=True)[0]

        def notices():
            """Collect only count prompts from the verified main journal."""
            return [
                text for _, text in native_user_messages(journal) if text.startswith("You have ")
            ]

        observed = _wait(notices, 60, "Missing main journal notice")
        assert _reader_succeeded(journal, reader)
        assert len(observed) == 1 and observed[0].startswith("You have 3 unread CCCC messages.")
        assert "STOCK-BUSY" not in observed[0] and len(observed[0].encode()) <= 1024
        assert len(team.history()["messages"]) == 6
        progress = sender.request_plugin_json(
            "GET", prefix + "/chat/messages/" + sent[0]["handle"] + "/progress"
        )
        assert progress["progress"]["recipient_count"] == 1
        assert counts() == (6, 3, 1)
        evidence = dict(
            native_messages=6,
            offline=1,
            foreground_reads=3,
            acknowledged=3,
            notices=1,
            notice_bytes=len(observed[0].encode()),
            unread=3,
            scoped_progress=True,
        )
        (args.run_root / "qualification.json").write_text(json.dumps(evidence, indent=2))
        print(json.dumps(evidence))


if __name__ == "__main__":
    main()
