"""Verify exact tool-result inclusion from private native Codex inference traces."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
from struct import pack
import subprocess
from typing import Any

import pytest

from houmao.agents.realm_controller.backends.codex_model_input import observe_codex_model_input


_TRACE = "c05e48d1-0e36-4adf-a5e2-2a40c8011c58"
_THREAD = "a05e48d1-0e36-4adf-a5e2-2a40c8011c58"
_INFERENCE = "b05e48d1-0e36-4adf-a5e2-2a40c8011c58"
_TURN = "d05e48d1-0e36-4adf-a5e2-2a40c8011c58"
_STARTED_AT = 42
_EXPECTED = {"handle": "msg_exact", "text": "selected text"}
_DIGEST = hashlib.sha256(
    json.dumps(_EXPECTED, separators=(",", ":"), sort_keys=True).encode()
).hexdigest()


def _write_bundle(
    root: Path,
    *,
    version: int,
    content: str,
    exit_code: int = 0,
    result: str = "inference_completed",
    result_thread: str = _THREAD,
) -> Path:
    """Write the qualified native wire shapes without invoking a model."""

    root.mkdir(mode=0o700)
    bundle = root / f"trace-{_TRACE}-{_THREAD}"
    payloads = bundle / "payloads"
    payloads.mkdir(parents=True)
    manifest = {
        "schema_version": version,
        "trace_id": _TRACE,
        "rollout_id": _THREAD,
        "root_thread_id": _THREAD,
        "started_at_unix_ms": _STARTED_AT,
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    request = {
        "input": [
            {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": (
                    f"Chunk ID: 165ee9\nProcess exited with code {exit_code}\n"
                    f"Original token count: 15\nOutput:\n{content}\n"
                ),
            },
        ]
    }
    payload = json.dumps(request).encode()
    reference: dict[str, Any] = {"kind": {"type": "inference_request"}}
    if version == 1:
        path = payloads / "request.json"
        path.write_bytes(payload)
        reference["path"] = str(path.relative_to(bundle))
    else:
        zstd = shutil.which("zstd")
        if zstd is None:
            pytest.skip("Native schema 3 fixture requires the optional zstd program")
        identifier = b"raw_payload:16"
        frame = pack("<HQ", len(identifier), len(payload)) + identifier + payload
        subprocess.run(
            [zstd, "-o", str(payloads / "000001.zst")],
            input=frame,
            check=True,
            capture_output=True,
        )
        reference.update(raw_payload_id=identifier.decode(), shard=1)

    common = {"schema_version": version, "rollout_id": _THREAD, "codex_turn_id": _TURN}
    events = [
        {
            **common,
            "thread_id": _THREAD,
            "payload": {
                "type": "inference_started",
                "inference_call_id": _INFERENCE,
                "thread_id": _THREAD,
                "codex_turn_id": _TURN,
                "request_payload": reference,
            },
        },
        {
            **common,
            "thread_id": result_thread,
            "payload": {
                "type": result,
                "inference_call_id": _INFERENCE,
                "response_id": "resp_1",
            },
        },
    ]
    (bundle / "trace.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("version", [1, 3])
def test_matches_only_exact_json_from_successful_native_model_input(
    tmp_path: Path, version: int
) -> None:
    """Match the gateway's canonical digest after verifying provider completion."""

    root = _write_bundle(tmp_path / "private", version=version, content=json.dumps(_EXPECTED))
    arguments = {
        "thread_id": _THREAD,
        "incarnation": "generation-1",
        "started_at_ms": _STARTED_AT,
        "requested": frozenset({_DIGEST, "f" * 64}),
    }
    result = observe_codex_model_input(root, **arguments)
    assert result == {
        _DIGEST: "codex_input_"
        + hashlib.sha256(f"generation-1\0{_THREAD}\0{_INFERENCE}\0{_DIGEST}".encode()).hexdigest()
    }
    assert observe_codex_model_input(root, **arguments) == result


@pytest.mark.parametrize(
    ("content", "exit_code", "result", "result_thread", "started_at"),
    [
        (json.dumps(_EXPECTED), 1, "inference_completed", _THREAD, _STARTED_AT),
        (json.dumps(_EXPECTED), 0, "inference_failed", _THREAD, _STARTED_AT),
        (json.dumps(_EXPECTED), 0, "inference_completed", _TRACE, _STARTED_AT),
        (json.dumps(_EXPECTED), 0, "inference_completed", _THREAD, _STARTED_AT + 1),
        (json.dumps(_EXPECTED)[:-1], 0, "inference_completed", _THREAD, _STARTED_AT),
        (json.dumps({"handle": "msg_exact"}), 0, "inference_completed", _THREAD, _STARTED_AT),
    ],
)
def test_partial_failed_foreign_or_historical_observations_are_unknown(
    tmp_path: Path,
    content: str,
    exit_code: int,
    result: str,
    result_thread: str,
    started_at: int,
) -> None:
    """A journal or command result alone provides insufficient presentation evidence."""

    root = _write_bundle(
        tmp_path / "private",
        version=1,
        content=content,
        exit_code=exit_code,
        result=result,
        result_thread=result_thread,
    )
    assert (
        observe_codex_model_input(
            root,
            thread_id=_THREAD,
            incarnation="generation-1",
            started_at_ms=started_at,
            requested=frozenset({_DIGEST}),
        )
        == {}
    )


def test_reads_complete_records_from_a_shard_with_an_open_final_frame(tmp_path: Path) -> None:
    """A live native writer can leave a compressed frame open after flushing records."""

    root = _write_bundle(tmp_path / "private", version=3, content=json.dumps(_EXPECTED))
    zstd = shutil.which("zstd")
    assert zstd is not None
    trailing_frame = subprocess.run(
        [zstd, "-c"],
        input=b"An unfinished following trace record.",
        check=True,
        capture_output=True,
    ).stdout
    shard = root / f"trace-{_TRACE}-{_THREAD}" / "payloads" / "000001.zst"
    with shard.open("ab") as stream:
        stream.write(trailing_frame[:8])
    assert _DIGEST in observe_codex_model_input(
        root,
        thread_id=_THREAD,
        incarnation="generation-1",
        started_at_ms=_STARTED_AT,
        requested=frozenset({_DIGEST}),
    )


def test_explicit_manager_body_requires_the_correlated_full_model_input() -> None:
    """Only a complete successful manager result with the same handle matches."""
    from houmao.agents.realm_controller.backends.codex_model_input import _tool_result_digests

    handle = "msg_team.actualMessage"
    original = "x" * 50 + "private marker\r\n"
    digest = hashlib.sha256(("managed-get-body\0" + handle + "\0" + original).encode()).hexdigest()
    base = f"houmao-mgr agents self chat --instance team get-body {handle}"
    document = json.dumps({"handle": handle, "body": original, "body_md5": "0" * 32})
    for command, body, matched in (
        (base, original, True),
        (base + " --print-json", document, True),
        (base + " > export.txt", original, False),
        (base + " | cat", original, False),
        (base.replace("get-body", "preview"), original, False),
        (base, original[:50], False),
        (base.replace(handle, "msg_team.another"), original, False),
    ):
        request = {
            "input": [
                {
                    "type": "function_call",
                    "name": "exec_command",
                    "call_id": "selected",
                    "arguments": json.dumps({"cmd": command}),
                },
                {
                    "type": "function_call_output",
                    "call_id": "selected",
                    "output": "Process exited with code 0\nOutput:\n" + body,
                },
            ]
        }
        assert bool(list(_tool_result_digests(request, {digest}))) is matched
