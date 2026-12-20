import pytest

from arogo.errors import ArogoError
from arogo.instance import single_instance


def test_second_instance_refused_and_lock_released(tmp_path):
    path = tmp_path / "state.sqlite3"
    with single_instance(path):
        with pytest.raises(ArogoError) as caught, single_instance(path):
            pytest.fail("Second instance acquired database")
        assert caught.value.code == "instance_running"
    with single_instance(path):
        pass


def test_instance_lock_released_after_failure(tmp_path):
    path = tmp_path / "state.sqlite3"
    with pytest.raises(RuntimeError), single_instance(path):
        raise RuntimeError("startup failed")
    with single_instance(path):
        pass
