"""Unit tests for Kimi workspace-trust pre-seeding."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from houmao.agents.kimi_workspace_trust import (
    KimiWorkspaceTrustError,
    ensure_kimi_workspace_trust,
    kimi_project_workspace_roots,
    kimi_workdir_key,
    kimi_workdir_slug,
    render_kimi_workspace_trust,
    resolve_kimi_git_project_root,
)

LIVE_VECTOR_WORKDIR = (
    "/data/ssd2/huangzhe/code/houmao/tmp/kimi-native-prompt-smoke/run-20260809T123938Z"
)
LIVE_VECTOR_KEY = "wd_run-20260809t123938z_8f56092721df"


def test_workdir_key_matches_recorded_kimi_0_34_live_vector() -> None:
    """Pin the algorithm against a record written by Kimi Code 0.34.0 itself."""

    assert kimi_workdir_key(LIVE_VECTOR_WORKDIR) == LIVE_VECTOR_KEY


def test_workdir_key_normalizes_trailing_slash() -> None:
    assert kimi_workdir_key(LIVE_VECTOR_WORKDIR + "/") == LIVE_VECTOR_KEY


def test_workdir_slug_edge_cases() -> None:
    assert kimi_workdir_slug("My Project") == "my-project"
    assert kimi_workdir_slug("UPPER_case.Dir") == "upper_case.dir"
    assert kimi_workdir_slug("--lead--trail--") == "lead--trail"
    assert kimi_workdir_slug("") == "workspace"
    assert kimi_workdir_slug(".") == "workspace"
    assert kimi_workdir_slug("..") == "workspace"
    long_slug = kimi_workdir_slug("a" * 50)
    assert len(long_slug) == 40
    truncated_with_dash = kimi_workdir_slug("a" * 39 + "-bcdef")
    assert truncated_with_dash == "a" * 39
    assert not truncated_with_dash.endswith("-")


def test_render_matches_kimi_json_document_shape() -> None:
    rendered = render_kimi_workspace_trust(Path("/tmp/example"), trusted_at_ms=1786282531421)
    assert rendered == '{"root":"/tmp/example","trustedAt":1786282531421}'
    assert not rendered.endswith("\n")


def test_ensure_projects_record_atomically(tmp_path: Path) -> None:
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    workdir.mkdir()

    projection = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000000
    )

    assert projection.state == "projected"
    assert projection.changed is True
    assert projection.workspace_key == kimi_workdir_key(workdir.resolve())
    assert projection.path.parent == home.resolve() / "workspace-trust"
    payload = json.loads(projection.path.read_text(encoding="utf-8"))
    assert payload == {"root": str(workdir.resolve()), "trustedAt": 1700000000000}
    assert oct(os.stat(projection.path).st_mode & 0o777) == "0o600"


def test_ensure_is_unchanged_for_matching_record(tmp_path: Path) -> None:
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    workdir.mkdir()
    first = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000000
    )
    before = first.path.read_bytes()

    second = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1899999999999
    )

    assert second.state == "unchanged"
    assert second.changed is False
    assert second.path.read_bytes() == before  # trustedAt is not churned


def test_ensure_repairs_drifted_record(tmp_path: Path) -> None:
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    workdir.mkdir()
    projection = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000000
    )
    projection.path.write_text('{"root":"/somewhere/else","trustedAt":1}', encoding="utf-8")

    repaired = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000001
    )

    assert repaired.state == "projected"
    payload = json.loads(repaired.path.read_text(encoding="utf-8"))
    assert payload["root"] == str(workdir.resolve())


def test_ensure_repairs_unparseable_record(tmp_path: Path) -> None:
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    workdir.mkdir()
    projection = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000000
    )
    projection.path.write_text("not json", encoding="utf-8")

    repaired = ensure_kimi_workspace_trust(
        home_path=home, working_directory=workdir, trusted_at_ms=1700000000001
    )

    assert repaired.state == "projected"


def test_ensure_rejects_non_regular_target(tmp_path: Path) -> None:
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    workdir.mkdir()
    key = kimi_workdir_key(workdir.resolve())
    (home / "workspace-trust" / key).mkdir(parents=True)

    with pytest.raises(KimiWorkspaceTrustError):
        ensure_kimi_workspace_trust(home_path=home, working_directory=workdir)


def test_distinct_workdirs_get_distinct_keys(tmp_path: Path) -> None:
    home = tmp_path / "home"
    work_a = tmp_path / "alpha"
    work_b = tmp_path / "beta"
    work_a.mkdir()
    work_b.mkdir()

    first = ensure_kimi_workspace_trust(home_path=home, working_directory=work_a)
    second = ensure_kimi_workspace_trust(home_path=home, working_directory=work_b)

    assert first.workspace_key != second.workspace_key
    assert first.path.is_file() and second.path.is_file()


def test_hash_prefix_matches_sha256_of_normalized_path() -> None:
    normalized = "/some/dir"
    expected = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
    assert kimi_workdir_key(normalized) == f"wd_dir_{expected}"


def test_git_project_root_returns_none_outside_git_or_at_repo_root(tmp_path: Path) -> None:
    """Non-Git directories and repo roots themselves have no distinct enclosing project root."""

    plain = tmp_path / "plain"
    plain.mkdir()
    assert resolve_kimi_git_project_root(plain) is None
    assert kimi_project_workspace_roots(plain) == (plain.resolve(),)

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert resolve_kimi_git_project_root(repo) is None
    assert kimi_project_workspace_roots(repo) == (repo.resolve(),)


def test_ensure_preseeds_cwd_and_enclosing_git_repo_root_idempotently(tmp_path: Path) -> None:
    """Regular Git subdirectories pre-seed both cwd and enclosing repo root atomically."""

    home = tmp_path / "home"
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    subdir = repo / "tmp" / "proj"
    subdir.mkdir(parents=True)

    assert resolve_kimi_git_project_root(subdir) == repo.resolve()
    assert kimi_project_workspace_roots(subdir) == (subdir.resolve(), repo.resolve())

    first = ensure_kimi_workspace_trust(
        home_path=home, working_directory=subdir, trusted_at_ms=1700000000000
    )
    assert first.state == "projected"
    assert first.changed is True
    assert first.workdir == subdir.resolve()
    assert first.additional_workdirs == (repo.resolve(),)
    assert first.additional_workspace_keys == (kimi_workdir_key(repo.resolve()),)
    assert len(first.additional_paths) == 1
    repo_trust_path = first.additional_paths[0]
    assert json.loads(first.path.read_text(encoding="utf-8")) == {
        "root": str(subdir.resolve()),
        "trustedAt": 1700000000000,
    }
    assert json.loads(repo_trust_path.read_text(encoding="utf-8")) == {
        "root": str(repo.resolve()),
        "trustedAt": 1700000000000,
    }
    payload = first.to_payload()
    assert payload["additional_workdirs"] == [str(repo.resolve())]
    assert payload["additional_workspace_keys"] == [kimi_workdir_key(repo.resolve())]

    before_sub = first.path.read_bytes()
    before_repo = repo_trust_path.read_bytes()
    second = ensure_kimi_workspace_trust(
        home_path=home, working_directory=subdir, trusted_at_ms=1899999999999
    )
    assert second.state == "unchanged"
    assert second.changed is False
    assert first.path.read_bytes() == before_sub
    assert repo_trust_path.read_bytes() == before_repo


def test_ensure_preseeds_linked_git_worktree_and_main_repo_root(tmp_path: Path) -> None:
    """Linked Git worktrees (`.git` file + `commondir`) seed cwd, worktree root, and main repo."""

    home = tmp_path / "home"
    main_repo = tmp_path / "main-repo"
    wt_meta = main_repo / ".git" / "worktrees" / "wt-1"
    wt_meta.mkdir(parents=True)
    (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")

    wt_root = tmp_path / "wt-1"
    wt_subdir = wt_root / "nested" / "app"
    wt_subdir.mkdir(parents=True)
    (wt_root / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")

    assert resolve_kimi_git_project_root(wt_subdir) == main_repo.resolve()
    assert kimi_project_workspace_roots(wt_subdir) == (
        wt_subdir.resolve(),
        wt_root.resolve(),
        main_repo.resolve(),
    )

    projection = ensure_kimi_workspace_trust(
        home_path=home, working_directory=wt_subdir, trusted_at_ms=1700000000123
    )
    assert projection.state == "projected"
    assert projection.additional_workdirs == (wt_root.resolve(), main_repo.resolve())
    for root, trust_path in zip(
        (wt_subdir.resolve(), wt_root.resolve(), main_repo.resolve()),
        (projection.path, *projection.additional_paths),
        strict=True,
    ):
        assert trust_path.is_file()
        assert json.loads(trust_path.read_text(encoding="utf-8")) == {
            "root": str(root),
            "trustedAt": 1700000000123,
        }


def test_ensure_handles_git_submodule_pointer_without_commondir(tmp_path: Path) -> None:
    """Submodule `.git` pointer files without `commondir` resolve to the submodule root."""

    home = tmp_path / "home"
    super_repo = tmp_path / "super"
    module_gitdir = super_repo / ".git" / "modules" / "child"
    module_gitdir.mkdir(parents=True)
    submod_root = super_repo / "child"
    submod_sub = submod_root / "src"
    submod_sub.mkdir(parents=True)
    (submod_root / ".git").write_text(f"gitdir: {module_gitdir}\n", encoding="utf-8")

    assert resolve_kimi_git_project_root(submod_sub) == submod_root.resolve()
    assert kimi_project_workspace_roots(submod_sub) == (submod_sub.resolve(), submod_root.resolve())
    projection = ensure_kimi_workspace_trust(home_path=home, working_directory=submod_sub)
    assert projection.additional_workdirs == (submod_root.resolve(),)


def test_ensure_rejects_symlink_trust_dir_or_enclosing_root_target(tmp_path: Path) -> None:
    """Reject symlinked workspace-trust directories and symlinked enclosing-root targets."""

    home = tmp_path / "home"
    outside = tmp_path / "outside"
    outside.mkdir()
    home.mkdir()
    (home / "workspace-trust").symlink_to(outside)
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(KimiWorkspaceTrustError, match="not a directory"):
        ensure_kimi_workspace_trust(home_path=home, working_directory=workdir)

    home2 = tmp_path / "home2"
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    subdir = repo / "sub"
    subdir.mkdir()
    trust_dir = home2 / "workspace-trust"
    trust_dir.mkdir(parents=True)
    decoy = tmp_path / "decoy.json"
    decoy.write_text("{}", encoding="utf-8")
    (trust_dir / kimi_workdir_key(repo.resolve())).symlink_to(decoy)

    with pytest.raises(KimiWorkspaceTrustError, match="not a regular file"):
        ensure_kimi_workspace_trust(home_path=home2, working_directory=subdir)
