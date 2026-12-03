"""Verify explicit native-child identity selection and ownership boundaries."""

from pathlib import Path

import pytest

from houmao.agents.realm_controller.backends import native_identity


def test_default_keeps_existing_identity() -> None:
    """An unconfigured launch retains the existing subprocess behavior."""
    assert native_identity.prepare_native_identity({}, []) is None


@pytest.mark.parametrize(
    "environment",
    [
        {"NATIVE_PROCESS_UID": "1000"},
        {"NATIVE_PROCESS_UID": "0", "NATIVE_PROCESS_GID": "1000"},
        {"NATIVE_PROCESS_UID": "invalid", "NATIVE_PROCESS_GID": "1000"},
    ],
)
def test_invalid_identity_is_rejected(environment: dict[str, str]) -> None:
    """Partial, root, and malformed native identities fail explicitly."""
    with pytest.raises(ValueError):
        native_identity.prepare_native_identity(environment, [])


def test_unprivileged_controller_cannot_select_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """An ordinary caller cannot promote this operation into an ownership change."""
    monkeypatch.setattr(native_identity.os, "geteuid", lambda: 1000)
    with pytest.raises(ValueError, match="root controller"):
        native_identity.prepare_native_identity(
            {"NATIVE_PROCESS_UID": "1001", "NATIVE_PROCESS_GID": "1001"}, []
        )


def test_only_native_home_changes_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Traversal permissions do not transfer ownership of controller files."""
    home = tmp_path / "native"
    home.mkdir()
    (home / "config").write_text("native")
    private = tmp_path / "authorization.sqlite3"
    private.write_text("controller")
    owners: list[Path] = []
    monkeypatch.setattr(native_identity.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        native_identity.os, "chown", lambda path, *args, **kwargs: owners.append(Path(path))
    )
    monkeypatch.setattr(native_identity.os, "chmod", lambda *args: None)
    selected = native_identity.prepare_native_identity(
        {"NATIVE_PROCESS_UID": "1001", "NATIVE_PROCESS_GID": "1001"}, [home]
    )
    assert selected == native_identity.NativeProcessIdentity(1001, 1001)
    assert set(owners) == {home, home / "config"}
    assert private not in owners
