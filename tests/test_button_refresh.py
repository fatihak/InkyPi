import threading
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from PIL import Image

from model import Playlist, PlaylistManager, RefreshInfo
from plugins.image_album.image_album import ImageAlbum, ImmichProvider
from refresh_task import ManualRequest, ManualRefresh, RefreshTask
from utils.image_utils import compute_image_hash


def test_button_requests_are_dropped_while_refresh_is_in_progress(tmp_path, monkeypatch):
    image = Image.new("RGB", (4, 4), "red")
    image.save(tmp_path / "current.png")
    latest = RefreshInfo("Playlist", "test", None, compute_image_hash(image), "Default", "one")
    playlist = Playlist("Default", "00:00", "24:00", [{
        "plugin_id": "test", "name": "one", "plugin_settings": {}, "refresh": {}
    }], current_plugin_index=0)
    manager = PlaylistManager([playlist])
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: "UTC" if key == "timezone" else default
    config.get_playlist_manager.return_value = manager
    config.get_refresh_info.side_effect = lambda: config.refresh_info
    config.refresh_info = latest
    config.current_image_file = str(tmp_path / "current.png")
    config.plugin_image_dir = str(tmp_path)
    config.get_plugin.return_value = {"id": "test"}
    plugin = Mock()
    plugin.config = {}
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    entered, release = threading.Event(), threading.Event()
    display = Mock()
    display.display_image.side_effect = lambda *args, **kwargs: (entered.set(), release.wait(5))
    task = RefreshTask(config, display)
    task.start()
    try:
        assert task.request_button_action("force_display")
        assert entered.wait(2)
        assert not task.request_button_action("force_display")
        release.set()
        assert task.refresh_event.wait(2)
        assert display.display_image.call_count == 1
        plugin.generate_image.assert_not_called()
        plugin.generate_image.return_value = Image.new("RGB", (4, 4), "red")
        assert task.request_button_action("new_photo")
        assert task.refresh_event.wait(2)
        assert display.display_image.call_count == 1
        plugin.generate_image.assert_called_once()
    finally:
        release.set()
        task.stop()


def test_non_album_buttons_navigate_playlist():
    playlist = Playlist("Default", "00:00", "24:00", [
        {"plugin_id": "test", "name": name, "plugin_settings": {}, "refresh": {}}
        for name in ("one", "two")
    ], current_plugin_index=0)
    latest = RefreshInfo("Playlist", "test", None, None, "Default", "one")
    task = RefreshTask(Mock(), Mock())
    action = task._button_refresh("previous", PlaylistManager([playlist]), latest, datetime.now(timezone.utc))
    assert action.plugin_instance.name == "two"
    assert playlist.current_plugin_index == 0
    action.complete(datetime.now(timezone.utc))
    assert playlist.current_plugin_index == 1


def test_failed_display_rolls_back_photo_history(tmp_path, monkeypatch):
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "album"}
    plugin = ImageAlbum({"id": "image_album"})
    old_image = Image.new("RGB", (4, 4), "red")
    old_hash = compute_image_hash(old_image)
    state = plugin._select_history(settings)
    state["entries"] = [{"asset_id": "first", "hash": old_hash, "snapshot": None}]
    state["index"] = 0
    monkeypatch.setattr(ImmichProvider, "get_image", lambda *args, **kwargs: (Image.new("RGB", (4, 4), "blue"), "second"))
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    playlist = Playlist("Default", "00:00", "24:00", [{
        "plugin_id": "image_album", "name": "one", "plugin_settings": settings, "refresh": {}
    }], current_plugin_index=0)
    cache = tmp_path / "image_album_one.png"
    old_image.save(cache)
    current = tmp_path / "current.png"
    old_image.save(current)
    latest = RefreshInfo("Playlist", "image_album", None, old_hash, "Default", "one")
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: {
        "timezone": "UTC", "orientation": "horizontal"
    }.get(key, default)
    config.get_resolution.return_value = (4, 4)
    config.load_env_key.return_value = "key"
    config.get_playlist_manager.return_value = PlaylistManager([playlist])
    config.get_refresh_info.return_value = latest
    config.get_plugin.return_value = {"id": "image_album"}
    config.plugin_image_dir = str(tmp_path)
    config.current_image_file = str(current)
    display = Mock()
    display.display_image.side_effect = RuntimeError("display failed")
    task = RefreshTask(config, display)
    task.start()
    try:
        assert task.request_button_action("new_photo")
        assert task.refresh_event.wait(2)
        assert isinstance(task.refresh_result["exception"], RuntimeError)
        state = plugin._histories[("http://immich", "album")]
        assert [entry["asset_id"] for entry in state["entries"]] == ["first"]
        assert state["index"] == 0
        assert playlist.plugins[0].latest_refresh_time is None
        with Image.open(cache) as image:
            assert image.getpixel((0, 0)) == (255, 0, 0)
        assert set(tmp_path.iterdir()) == {cache, current}
    finally:
        task.stop()


def test_first_photo_after_restart_can_go_back_to_existing_display(tmp_path, monkeypatch):
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "album"}
    plugin = ImageAlbum({"id": "image_album"})
    fetch = Mock(return_value=(Image.new("RGB", (4, 4), "blue"), "new"))
    monkeypatch.setattr(ImmichProvider, "get_image", fetch)
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    playlist = Playlist("Default", "00:00", "24:00", [{
        "plugin_id": "image_album", "name": "one", "plugin_settings": settings, "refresh": {}
    }], current_plugin_index=0)
    old_image = Image.new("RGB", (4, 4), "red")
    current = tmp_path / "current.png"
    old_image.save(current)
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: {
        "timezone": "UTC", "orientation": "horizontal"
    }.get(key, default)
    config.get_resolution.return_value = (4, 4)
    config.load_env_key.return_value = "key"
    config.get_playlist_manager.return_value = PlaylistManager([playlist])
    config.refresh_info = RefreshInfo("Playlist", "image_album", None,
                                      compute_image_hash(old_image), "Default", "one")
    config.get_refresh_info.side_effect = lambda: config.refresh_info
    config.get_plugin.return_value = {"id": "image_album"}
    config.plugin_image_dir = str(tmp_path)
    config.current_image_file = str(current)
    display = Mock()
    display.display_image.side_effect = lambda image, **kwargs: image.save(current)
    task = RefreshTask(config, display)
    task.start()
    try:
        assert task.request_button_action("new_photo")
        assert task.refresh_event.wait(2)
        assert task.request_button_action("previous")
        assert task.refresh_event.wait(2)
        with Image.open(current) as image:
            assert image.getpixel((0, 0)) == (255, 0, 0)
        assert fetch.call_count == 1
    finally:
        task.stop()


def test_manual_failure_is_not_overwritten_by_pending_button(monkeypatch):
    failed = Mock(config={})
    failed.generate_image.side_effect = RuntimeError("manual failed")
    succeeded = Mock(config={})
    succeeded.generate_image.return_value = Image.new("RGB", (2, 2), "blue")
    monkeypatch.setattr("refresh_task.get_plugin_instance",
                        lambda config: failed if config["id"] == "manual" else succeeded)
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: "UTC" if key == "timezone" else default
    config.get_plugin.side_effect = lambda plugin_id: {"id": plugin_id}
    config.refresh_info = RefreshInfo("Manual Update", "manual", None, None)
    config.get_refresh_info.side_effect = lambda: config.refresh_info
    button_done = threading.Event()
    config.write_config.side_effect = button_done.set
    task = RefreshTask(config, Mock())
    task._button_refresh = lambda *args: ManualRefresh("button", {})
    manual = ManualRequest(ManualRefresh("manual", {}))
    task.manual_update_request = manual
    task.button_request = "next_plugin"
    task.start()
    try:
        assert manual.done.wait(2)
        assert button_done.wait(2)
        assert str(manual.exception) == "manual failed"
    finally:
        task.stop()


def test_manual_update_raises_its_own_failure(monkeypatch):
    plugin = Mock(config={})
    plugin.generate_image.side_effect = RuntimeError("manual failed")
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: "UTC" if key == "timezone" else default
    config.get_plugin.return_value = {"id": "test"}
    config.get_refresh_info.return_value = RefreshInfo("Manual Update", "test", None, None)
    task = RefreshTask(config, Mock())
    task.start()
    try:
        with pytest.raises(RuntimeError, match="manual failed"):
            task.manual_update(ManualRefresh("test", {}))
    finally:
        task.stop()


def test_failed_button_navigation_does_not_advance_playlist(monkeypatch, tmp_path):
    plugin = Mock(config={})
    plugin.generate_image.side_effect = RuntimeError("fetch failed")
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    playlist = Playlist("Default", "00:00", "24:00", [
        {"plugin_id": "test", "name": name, "plugin_settings": {}, "refresh": {}}
        for name in ("one", "two", "three")
    ], current_plugin_index=0)
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: "UTC" if key == "timezone" else default
    config.get_playlist_manager.return_value = PlaylistManager([playlist])
    config.get_refresh_info.return_value = RefreshInfo("Playlist", "test", None, None, "Default", "one")
    config.get_plugin.return_value = {"id": "test"}
    config.plugin_image_dir = str(tmp_path)
    task = RefreshTask(config, Mock())
    task.start()
    try:
        assert task.request_button_action("next_plugin")
        assert task.refresh_event.wait(2)
        assert playlist.current_plugin_index == 0
        assert playlist.get_next_plugin().name == "two"
    finally:
        task.stop()


def test_scheduled_selection_does_not_advance_before_success():
    playlist = Playlist("Default", "00:00", "24:00", [
        {"plugin_id": "test", "name": name, "plugin_settings": {}, "refresh": {}}
        for name in ("one", "two")
    ], current_plugin_index=0)
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: default
    task = RefreshTask(config, Mock())
    latest = RefreshInfo("Playlist", "test", None, None, "Default", "one")
    selected_playlist, selected = task._determine_next_plugin(
        PlaylistManager([playlist]), latest, datetime.now(timezone.utc)
    )
    assert selected_playlist is playlist
    assert selected.name == "two"
    assert playlist.current_plugin_index == 0
