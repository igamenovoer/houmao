"""Verify explicit native-child identity selection and ownership boundaries."""

from pathlib import Path
import stat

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


def test_ancestor_traversal_helpers_grant_execute_only_bits_and_detect_missing_bits(
    tmp_path: Path,
) -> None:
    """Factoring ancestor checks preserves 0o711 without exposing 0o066 read or write bits."""

    run_dir = tmp_path / "run"
    runtime_dir = run_dir / "runtime"
    dispatch_dir = runtime_dir / "native-dispatch"
    dispatch_dir.mkdir(parents=True)
    run_dir.chmod(0o700)
    runtime_dir.chmod(0o700)
    dispatch_dir.chmod(0o750)

    assert not native_identity.ancestors_allow_native_traversal((dispatch_dir,))
    native_identity.ensure_native_ancestor_traversal((dispatch_dir,))

    assert stat.S_IMODE(run_dir.stat().st_mode) == 0o711
    assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o711
    assert stat.S_IMODE(dispatch_dir.stat().st_mode) == 0o750
    assert native_identity.ancestors_allow_native_traversal((dispatch_dir,))


def test_ancestor_traversal_helpers_reject_relative_and_missing_paths(tmp_path: Path) -> None:
    """Relative paths fail explicitly and missing ancestors report traversal unavailable."""

    with pytest.raises(ValueError, match="absolute"):
        native_identity.ensure_native_ancestor_traversal((Path("relative/path"),))
    assert not native_identity.ancestors_allow_native_traversal((Path("relative/path"),))
    assert not native_identity.ancestors_allow_native_traversal(
        (tmp_path / "does-not-exist" / "leaf",)
    )
