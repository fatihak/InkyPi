import json
import queue
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import Flask
from jinja2 import FileSystemLoader
from PIL import Image

from blueprints.playlist import playlist_bp
from blueprints.plugin import plugin_bp
from model import Playlist, PlaylistManager, RefreshInfo
from refresh_task import PlaylistRefresh, RefreshTask


START = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)


@pytest.fixture
def scheduler(tmp_path, monkeypatch):
    playlist = Playlist("Default", "00:00", "24:00", [
        {"plugin_id": "image_album", "name": "Album",
         "plugin_settings": {"albumProvider": "Immich", "photoIntervalMinutes": "15"},
         "refresh": {"interval": 86400}},
        {"plugin_id": "weather", "name": "Weather", "plugin_settings": {}, "refresh": {}},
    ], current_plugin_index=0)
    manager = PlaylistManager([playlist])
    config = Mock()
    config.get_config.side_effect = lambda key, default=None: {
        "plugin_cycle_interval_seconds": 3600, "timezone": "UTC"
    }.get(key, default)
    config.get_playlist_manager.return_value = manager
    config.refresh_info = RefreshInfo("Playlist", "image_album", START.isoformat(), "old", "Default", "Album")
    config.get_refresh_info.side_effect = lambda: config.refresh_info
    config.get_plugin.side_effect = lambda plugin_id: {"id": plugin_id}
    config.plugin_image_dir = str(tmp_path)
    config.current_image_file = str(tmp_path / "current.png")
    updates = queue.Queue()
    config.write_config.side_effect = lambda: updates.put(config.refresh_info.to_dict())
    plugin = Mock()
    plugin.config = {}
    plugin.navigate_image.side_effect = lambda *args: Image.new("RGB", (4, 4), "blue")
    plugin.generate_image.side_effect = lambda *args: Image.new("RGB", (4, 4), "red")
    monkeypatch.setattr("refresh_task.get_plugin_instance", lambda _: plugin)
    task = RefreshTask(config, Mock())
    clock = [START]
    monkeypatch.setattr(task, "_get_current_datetime", lambda: clock[0])
    yield task, clock, config, playlist, plugin, updates
    task.stop()


def advance(task, clock, minutes):
    clock[0] = START + timedelta(minutes=minutes)
    task.signal_config_change()


def test_photos_do_not_postpone_hourly_rotation_and_restart_preserves_deadlines(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    task.start()
    for minute in (15, 30, 45):
        advance(task, clock, minute)
        info = updates.get(timeout=2)
        assert info["plugin_instance"] == "Album"
        assert info["rotation_time"] == START.isoformat()
        assert info["photo_refresh_time"] == clock[0].isoformat()

    restarted_info = RefreshInfo.from_dict(info)
    restarted_task = RefreshTask(config, Mock())
    restarted_task.schedule_start = clock[0]
    deadlines = restarted_task._deadlines(config.get_playlist_manager(), restarted_info, clock[0])
    assert deadlines == {"rotation": START + timedelta(hours=1), "photo": START + timedelta(hours=1)}

    advance(task, clock, 60)
    info = updates.get(timeout=2)
    assert info["plugin_instance"] == "Weather"
    assert info["rotation_time"] == clock[0].isoformat()
    assert playlist.current_plugin_index == 1
    assert plugin.navigate_image.call_count == 3


def test_single_album_changes_photo_when_both_deadlines_coincide(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    playlist.plugins.pop()
    config.refresh_info.photo_refresh_time = (START + timedelta(minutes=45)).isoformat()
    task.start()
    advance(task, clock, 60)
    info = updates.get(timeout=2)
    assert info["plugin_instance"] == "Album"
    assert info["rotation_time"] == clock[0].isoformat()
    assert plugin.navigate_image.call_count == 1


def test_reselecting_cached_single_album_keeps_pending_photo_deadline(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    playlist.plugins.pop()
    photo_time = START + timedelta(minutes=45, seconds=30)
    config.refresh_info.photo_refresh_time = photo_time.isoformat()
    playlist.plugins[0].latest_refresh_time = photo_time.isoformat()
    Image.new("RGB", (4, 4), "red").save(
        f"{config.plugin_image_dir}/{playlist.plugins[0].get_image_path()}"
    )
    task.start()
    advance(task, clock, 60)
    info = updates.get(timeout=2)
    assert info["photo_refresh_time"] == photo_time.isoformat()
    assert plugin.navigate_image.call_count == 0

    clock[0] = START + timedelta(minutes=60, seconds=30)
    task.signal_config_change()
    updates.get(timeout=2)
    assert plugin.navigate_image.call_count == 1


@pytest.mark.parametrize("button", ["new_photo", "previous", "next"])
def test_button_photo_resets_only_photo_deadline(scheduler, button):
    task, clock, config, playlist, plugin, updates = scheduler
    task.start()
    advance(task, clock, 5)
    with task.condition:
        task.button_request = button
        task.condition.notify_all()
    info = updates.get(timeout=2)
    assert info["rotation_time"] == START.isoformat()
    assert info["photo_refresh_time"] == clock[0].isoformat()
    deadlines = task._deadlines(config.get_playlist_manager(), config.refresh_info, clock[0])
    assert deadlines["rotation"] == START + timedelta(hours=1)
    assert deadlines["photo"] == START + timedelta(minutes=20)

    advance(task, clock, 20)
    updates.get(timeout=2)
    assert plugin.navigate_image.call_count == 2


def test_failed_photo_is_retried_without_advancing_timers(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    failed = threading.Event()

    def navigate(*args):
        if not failed.is_set():
            failed.set()
            raise RuntimeError("Immich unavailable")
        return Image.new("RGB", (4, 4), "blue")

    plugin.navigate_image.side_effect = navigate
    task.start()
    advance(task, clock, 15)
    assert failed.wait(2)
    assert task.refresh_event.wait(2)
    assert task.retry_after["photo"] == clock[0] + timedelta(minutes=1)
    assert config.refresh_info.refresh_time == START.isoformat()
    assert updates.empty()

    advance(task, clock, 16)
    info = updates.get(timeout=2)
    assert info["rotation_time"] == START.isoformat()
    assert info["photo_refresh_time"] == clock[0].isoformat()
    assert plugin.navigate_image.call_count == 2


def test_failed_rotation_retries_even_if_photo_succeeds(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    config.refresh_info.photo_refresh_time = (START + timedelta(minutes=45)).isoformat()
    failed = threading.Event()

    def generate(*args):
        if not failed.is_set():
            failed.set()
            raise RuntimeError("Weather unavailable")
        return Image.new("RGB", (4, 4), "red")

    plugin.generate_image.side_effect = generate
    task.start()
    advance(task, clock, 60)
    assert failed.wait(2)
    info = updates.get(timeout=2)
    assert info["plugin_instance"] == "Album"
    assert task.retry_after["rotation"] == clock[0] + timedelta(minutes=1)
    assert playlist.current_plugin_index == 0

    advance(task, clock, 61)
    info = updates.get(timeout=2)
    assert info["plugin_instance"] == "Weather"
    assert playlist.current_plugin_index == 1
    assert plugin.generate_image.call_count == 2


def test_display_now_starts_new_playlist_duration(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    task.start()
    advance(task, clock, 10)
    task.manual_update(PlaylistRefresh(playlist, playlist.plugins[1], force=True, playlist_index=1))
    info = updates.get(timeout=2)
    assert info["rotation_time"] == clock[0].isoformat()
    assert playlist.current_plugin_index == 1
    assert task._deadlines(config.get_playlist_manager(), config.refresh_info, clock[0])["rotation"] == (
        clock[0] + timedelta(hours=1)
    )


def test_changing_photo_interval_wakes_and_recalculates_schedule(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    task.start()
    advance(task, clock, 10)
    playlist.plugins[0].settings["photoIntervalMinutes"] = "5"
    task.signal_config_change()
    info = updates.get(timeout=2)
    assert info["plugin_instance"] == "Album"
    assert info["rotation_time"] == START.isoformat()


def test_photo_schedule_is_opt_in_and_only_for_active_immich_item(scheduler):
    task, clock, config, playlist, plugin, updates = scheduler
    task.schedule_start = START
    instance = playlist.plugins[0]
    manager = config.get_playlist_manager()
    instance.settings.pop("photoIntervalMinutes")
    assert set(task._deadlines(manager, config.refresh_info, clock[0])) == {"rotation"}
    instance.settings["photoIntervalMinutes"] = "0"
    assert set(task._deadlines(manager, config.refresh_info, clock[0])) == {"rotation"}
    instance.settings["photoIntervalMinutes"] = "15"
    instance.settings["albumProvider"] = "other"
    assert set(task._deadlines(manager, config.refresh_info, clock[0])) == {"rotation"}
    instance.settings["albumProvider"] = "Immich"
    playlist.end_time = "09:00"
    assert set(task._deadlines(manager, config.refresh_info, clock[0])) == {"rotation"}


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(plugin_bp)
    app.register_blueprint(playlist_bp)
    playlist = Playlist("Default", "00:00", "24:00", [{
        "plugin_id": "image_album", "name": "Album",
        "plugin_settings": {"albumProvider": "Immich"}, "refresh": {"interval": 3600}
    }])
    config = Mock()
    config.get_playlist_manager.return_value = PlaylistManager([playlist])
    app.config["DEVICE_CONFIG"] = config
    app.config["REFRESH_TASK"] = Mock()
    return app.test_client(), app, playlist


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "525601", "abc"])
def test_invalid_photo_interval_is_rejected(client, value):
    web, app, playlist = client
    response = web.put("/update_plugin_instance/Album", data={
        "plugin_id": "image_album", "photoIntervalMinutes": value
    })
    assert response.status_code == 400
    assert playlist.plugins[0].settings == {"albumProvider": "Immich"}
    app.config["DEVICE_CONFIG"].write_config.assert_not_called()


def test_saving_photo_interval_wakes_scheduler(client):
    web, app, playlist = client
    response = web.put("/update_plugin_instance/Album", data={
        "plugin_id": "image_album", "albumProvider": "Immich", "photoIntervalMinutes": "15"
    })
    assert response.status_code == 200
    assert playlist.plugins[0].settings["photoIntervalMinutes"] == "15"
    app.config["REFRESH_TASK"].signal_config_change.assert_called_once()


def test_album_edit_page_shows_saved_photo_interval(client, monkeypatch):
    web, app, playlist = client
    src = Path(__file__).resolve().parents[1] / "src"
    app.jinja_loader = FileSystemLoader([src / "templates", src / "plugins"])
    app.config["DEVICE_CONFIG"].get_plugin.return_value = {"id": "image_album", "display_name": "Image Album"}
    playlist.plugins[0].settings["photoIntervalMinutes"] = "15"
    plugin = Mock()
    plugin.generate_settings_template.return_value = {"settings_template": "image_album/settings.html"}
    monkeypatch.setattr("blueprints.plugin.get_plugin_instance", lambda _: plugin)
    response = web.get("/plugin/image_album?instance=Album")
    assert response.status_code == 200
    assert b"Automatic photo change (minutes)" in response.data
    assert b'"photoIntervalMinutes": "15"' in response.data


def test_new_album_rejects_invalid_photo_interval(client):
    web, app, playlist = client
    response = web.post("/add_plugin", data={
        "plugin_id": "image_album", "photoIntervalMinutes": "0",
        "refresh_settings": json.dumps({"playlist": "Default", "instance_name": "New",
                                        "refreshType": "interval", "interval": "1", "unit": "hour"})
    })
    assert response.status_code == 400
    assert len(playlist.plugins) == 1
