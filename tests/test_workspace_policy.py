"""Workspace admission and access must share the relative-path protection policy."""

import os
import subprocess

import pytest
from test_native_tools import grant, invoke

from arogo.errors import ArogoError
from arogo.filesystem import identity, parts
from arogo.resources import WorkspaceApproval, approve_workspace, save_resource


@pytest.fixture
def directory_alias(tmp_path):
    aliases = []

    def create(target, alias=None):
        alias = alias or tmp_path / f"alias-{len(aliases)}"
        if os.name == "nt":
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(alias), str(target)],
                capture_output=True,
                timeout=5,
            )
            if result.returncode:
                pytest.skip("Windows junction creation is unavailable on this host")
        else:
            try:
                alias.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                pytest.skip(f"Directory symlinks unavailable: {exc}")
        aliases.append(alias)
        return alias

    yield create
    for alias in aliases:
        if os.name == "nt":
            alias.rmdir()  # Remove only the junction, never its target.
        else:
            alias.unlink()


def assert_not_saved(store):
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM tool_resources").fetchone()[0] == 0
        assert (
            db.execute(
                "SELECT count(*) FROM spending_decisions WHERE kind='resource_approval'"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize(
    "name",
    [".git", ".GiT", "secrets", "credentials", ".aws", ".azure", ".gnupg", ".env.local"],
)
@pytest.mark.parametrize("nested", [False, True], ids=["root", "ancestor"])
def test_protected_workspace_roots_are_rejected_without_persistence(store, tmp_path, name, nested):
    directory = tmp_path / name
    if nested:
        directory /= "ordinary"
    directory.mkdir(parents=True)
    with pytest.raises(ArogoError) as caught:
        approve_workspace(store, WorkspaceApproval(id="work", path=str(directory), approve=True))
    assert caught.value.code == "workspace_configuration"
    assert caught.value.no_effect
    assert_not_saved(store)


@pytest.mark.parametrize("name", [".git", "secrets", ".aws"])
def test_canonical_workspace_target_is_checked(store, tmp_path, directory_alias, name):
    target = tmp_path / name
    directory = target / "ordinary"
    directory.mkdir(parents=True)
    alias = directory_alias(target)
    with pytest.raises(ArogoError) as caught:
        approve_workspace(
            store, WorkspaceApproval(id="work", path=str(alias / "ordinary"), approve=True)
        )
    assert caught.value.code == "workspace_configuration" and caught.value.no_effect
    assert_not_saved(store)


@pytest.mark.parametrize("name", [".azure", ".gnupg"])
def test_operator_configuration_is_also_denied_beneath_a_workspace(name):
    with pytest.raises(ArogoError) as caught:
        parts(f"{name}/ordinary.txt")
    assert caught.value.code == "path_denied" and caught.value.no_effect


@pytest.mark.parametrize("aliased", [False, True], ids=["protected-root", "protected-target"])
@pytest.mark.parametrize("operation", ["file_read", "file_create"])
def test_legacy_unsafe_scope_is_denied_through_gateway(
    engine, tmp_path, directory_alias, aliased, operation
):
    target = tmp_path / "secrets"
    directory = target / "ordinary"
    directory.mkdir(parents=True)
    directory.joinpath("visible.txt").write_text("PRIVATE TEST CONTENT", encoding="utf-8")
    root = directory_alias(target) / "ordinary" if aliased else directory
    resource = save_resource(
        engine.store,
        "legacy",
        "workspace",
        {"path": str(root), "identity": identity(root), "read_only": False},
    )
    grant(engine, operation, resource)
    arguments = {"workspace": "legacy", "path": "visible.txt"}
    if operation == "file_create":
        arguments.update(path="new.txt", content="must not be written")
    with pytest.raises(ArogoError) as caught:
        invoke(engine, operation, arguments)
    assert caught.value.code == "path_denied" and caught.value.no_effect
    assert not directory.joinpath("new.txt").exists()
    with engine.store.connect() as db:
        receipt = db.execute("SELECT status,result FROM tool_receipts").fetchone()
    assert receipt["status"] == "denied"
    assert "PRIVATE TEST CONTENT" not in receipt["result"]


def test_normal_workspace_still_approves_with_exact_identity(store, tmp_path):
    directory = tmp_path / "ordinary"
    directory.mkdir()
    resource = approve_workspace(
        store, WorkspaceApproval(id="work", path=str(directory), approve=True)
    )
    assert resource["config"] == {
        "path": str(directory.resolve()),
        "identity": identity(directory),
        "read_only": True,
    }


def test_approved_root_moved_under_protected_ancestor_is_denied(engine, tmp_path, directory_alias):
    original = tmp_path / "ordinary"
    original.joinpath("child").mkdir(parents=True)
    resource = approve_workspace(
        engine.store,
        WorkspaceApproval(id="work", path=str(original / "child"), approve=True),
    )
    grant(engine, "file_read", resource)
    target = tmp_path / "secrets"
    original.rename(target)
    directory_alias(target, alias=original)
    target.joinpath("child", "visible.txt").write_text("PRIVATE TEST CONTENT", encoding="utf-8")
    assert identity(original / "child") == resource["config"]["identity"]
    with pytest.raises(ArogoError) as caught:
        invoke(engine, "file_read", {"workspace": "work", "path": "visible.txt"})
    assert caught.value.code == "path_denied" and caught.value.no_effect
