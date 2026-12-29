import shutil

import pytest

from arogo import install as installer
from arogo.errors import ArogoError
from arogo.instance import single_instance


def build(folder, version):
    (folder / "python").mkdir(parents=True)
    (folder / "python/python.exe").write_text(version)
    (folder / "Start Arogo.cmd").write_text(version)
    (folder / "Install Arogo.cmd").write_text(version)
    return folder


@pytest.fixture
def place(tmp_path):
    return tmp_path / "Programs/Arogo", tmp_path / "Data/arogo.sqlite3"


def test_installing_then_updating_leaves_the_data_alone(tmp_path, place):
    target, database = place
    assert installer.install(build(tmp_path / "one", "1"), target, database) is False
    database.write_text("agents")
    (target / "python/old.dll").write_text("only in version 1")
    assert installer.install(build(tmp_path / "two", "2"), target, database) is True
    assert (target / "Start Arogo.cmd").read_text() == "2"
    assert not (target / "python/old.dll").exists() and not (target / "Install Arogo.cmd").exists()
    assert database.read_text() == "agents"
    assert [f.name for f in target.parent.iterdir()] == ["Arogo"]


def test_a_running_arogo_is_not_replaced(tmp_path, place):
    target, database = place
    installer.install(build(tmp_path / "one", "1"), target, database)
    with single_instance(database), pytest.raises(ArogoError) as refused:
        installer.install(build(tmp_path / "two", "2"), target, database)
    assert refused.value.code == "instance_running"
    assert (target / "Start Arogo.cmd").read_text() == "1"


def test_a_folder_that_is_not_arogo_is_never_replaced(tmp_path, place):
    target, database = place
    target.mkdir(parents=True)
    (target / "thesis.txt").write_text("mine")
    with pytest.raises(ArogoError) as refused:
        installer.install(build(tmp_path / "one", "1"), target, database)
    assert refused.value.code == "install_target"
    assert (target / "thesis.txt").read_text() == "mine"


@pytest.mark.parametrize("step", ["copy", "swap"])
def test_a_failed_update_keeps_the_earlier_version(tmp_path, place, monkeypatch, step):
    target, database = place
    installer.install(build(tmp_path / "one", "1"), target, database)
    two = build(tmp_path / "two", "2")

    def full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        if step == "copy":
            patch.setattr(shutil, "copyfile", full)
        else:
            rename = type(target).rename

            def busy(self, to):
                return full() if self.name == "Arogo.new" else rename(self, to)

            patch.setattr(type(target), "rename", busy)
        with pytest.raises(OSError):
            installer.install(two, target, database)
    assert (target / "Start Arogo.cmd").read_text() == "1"
    assert installer.install(two, target, database) is True  # Leftovers do not block a retry.
    assert (target / "Start Arogo.cmd").read_text() == "2"


def test_only_a_complete_build_can_be_installed(tmp_path, place):
    target, database = place
    partial = build(tmp_path / "one", "1")
    (partial / "python/python.exe").unlink()
    with pytest.raises(ArogoError):
        installer.install(partial, target, database)
    complete = build(target, "1")
    with pytest.raises(ArogoError):
        installer.install(complete, target, database)
    assert (target / "Start Arogo.cmd").read_text() == "1"
