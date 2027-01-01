import json
from unittest.mock import Mock

import pytest

from config import Config


def test_atomic_write_preserves_previous_configuration(tmp_path, monkeypatch):
    path = tmp_path / "device.json"
    path.write_text('{"name": "old"}')
    config = Config.__new__(Config)
    config.config_file = str(path)
    import threading
    config._write_lock = threading.RLock()
    config.config = {"name": "new"}
    config.playlist_manager = Mock()
    config.playlist_manager.to_dict.return_value = {}
    config.refresh_info = Mock()
    config.refresh_info.to_dict.return_value = {}

    config.write_config()
    assert json.loads(path.read_text())["name"] == "new"
    assert json.loads((tmp_path / "device.json.bak").read_text())["name"] == "old"
    path.write_text("")
    assert config.read_config()["name"] == "old"
    assert [saved.read_text() for saved in tmp_path.glob("device.json.corrupt-*")] == [""]


def test_failed_replace_leaves_existing_file_intact(tmp_path, monkeypatch):
    path = tmp_path / "device.json"
    path.write_text('{"name": "old"}')
    config = Config.__new__(Config)
    monkeypatch.setattr("config.os.replace", Mock(side_effect=OSError("disk error")))
    with pytest.raises(OSError, match="disk error"):
        config._atomic_write(str(path), {"name": "new"})
    assert json.loads(path.read_text()) == {"name": "old"}
    assert list(tmp_path.iterdir()) == [path]


def test_corrupt_config_is_preserved_before_defaults_are_written(tmp_path):
    import threading

    path = tmp_path / "device.json"
    path.write_text("{broken")
    config = Config.__new__(Config)
    config.config_file = str(path)
    config._write_lock = threading.RLock()
    config.config = config.read_config()
    config.playlist_manager = Mock()
    config.playlist_manager.to_dict.return_value = {}
    config.refresh_info = Mock()
    config.refresh_info.to_dict.return_value = {}

    config.write_config()

    preserved = list(tmp_path.glob("device.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == "{broken"
    assert json.loads(path.read_text())["name"] == "InkyPi"


def test_recovery_stops_if_corrupt_config_cannot_be_preserved(tmp_path, monkeypatch):
    path = tmp_path / "device.json"
    path.write_text("{broken")
    config = Config.__new__(Config)
    config.config_file = str(path)
    monkeypatch.setattr("config.shutil.copyfileobj", Mock(side_effect=OSError("disk error")))
    with pytest.raises(OSError, match="disk error"):
        config.read_config()
    assert path.read_text() == "{broken"
    assert list(tmp_path.iterdir()) == [path]
