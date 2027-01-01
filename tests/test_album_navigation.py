from unittest.mock import Mock
from io import BytesIO

import pytest
from PIL import Image

from plugins.image_album.image_album import ImageAlbum, ImmichProvider
from utils.image_utils import compute_image_hash


def test_immich_photo_history_and_new_photo(monkeypatch):
    ids = iter(["first", "second", "third"])
    calls = []

    def get_image(self, album, dimensions, resize=True, asset_id=None, exclude_id=None):
        calls.append((asset_id, exclude_id))
        return Image.new("RGB", (2, 2)), asset_id or next(ids)

    monkeypatch.setattr(ImmichProvider, "get_image", get_image)
    plugin = ImageAlbum({"id": "image_album"})
    config = Mock()
    config.get_config.return_value = "horizontal"
    config.get_resolution.return_value = (2, 2)
    config.load_env_key.return_value = "key"
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "album"}

    plugin.generate_image(settings, config).close()
    plugin.navigate_image(settings, config, "next").close()
    plugin.navigate_image(settings, config, "previous").close()
    plugin.navigate_image(settings, config, "next").close()
    plugin.navigate_image(settings, config, "new").close()
    assert calls == [(None, None), (None, "first"), ("first", "second"),
                     ("second", "first"), (None, "second")]
    state = plugin._histories[("http://immich", "album")]
    assert [entry["asset_id"] for entry in state["entries"]] == ["first", "second", "third"]

    plugin.navigate_image(settings, config, "previous").close()
    plugin.navigate_image(settings, config, "previous").close()
    with pytest.raises(RuntimeError, match="No previous photo"):
        plugin.navigate_image(settings, config, "previous")


def test_missing_photo_does_not_advance_history(monkeypatch):
    def get_image(self, album, dimensions, resize=True, asset_id=None, exclude_id=None):
        if asset_id:
            return None, None
        return Image.new("RGB", (2, 2)), "first" if exclude_id is None else "second"

    monkeypatch.setattr(ImmichProvider, "get_image", get_image)
    plugin = ImageAlbum({"id": "image_album"})
    config = Mock()
    config.get_config.return_value = "horizontal"
    config.get_resolution.return_value = (2, 2)
    config.load_env_key.return_value = "key"
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "album"}
    plugin.generate_image(settings, config).close()
    plugin.generate_image(settings, config).close()
    with pytest.raises(RuntimeError, match="Failed to load image"):
        plugin.navigate_image(settings, config, "previous")
    assert plugin._histories[("http://immich", "album")]["index"] == 1


def test_switching_albums_preserves_history_and_matches_cached_photo(tmp_path, monkeypatch):
    ids = iter([("a1", "red"), ("a2", "blue"), ("b1", "green")])

    def get_image(self, album, dimensions, resize=True, asset_id=None, exclude_id=None):
        if asset_id:
            return Image.new("RGB", (2, 2), "red"), asset_id
        selected, color = next(ids)
        return Image.new("RGB", (2, 2), color), selected

    monkeypatch.setattr(ImmichProvider, "get_image", get_image)
    plugin = ImageAlbum({"id": "image_album"})
    config = Mock()
    config.get_config.return_value = "horizontal"
    config.get_resolution.return_value = (2, 2)
    config.load_env_key.return_value = "key"
    album_a = {"albumProvider": "Immich", "url": "http://immich", "album": "A"}
    album_b = {**album_a, "album": "B"}
    for settings in (album_a, album_a, album_b):
        image = plugin.generate_image(settings, config)
        plugin.record_image_hash(compute_image_hash(image))
        image.close()
    cached = Image.new("RGB", (2, 2), "blue")
    cached_path = tmp_path / "current.png"
    cached.save(cached_path)
    plugin.prepare_navigation(album_a, str(cached_path), compute_image_hash(cached))
    result = plugin.navigate_image(album_a, config, "previous")
    result.close()
    assert plugin._histories[("http://immich", "A")]["index"] == 0
    assert ("http://immich", "B") in plugin._histories


def test_snapshot_rejects_a_stale_current_image(tmp_path, caplog):
    plugin = ImageAlbum({"id": "image_album"})
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "A"}
    path = tmp_path / "current.png"
    Image.new("RGB", (2, 2), "red").save(path)
    plugin.prepare_navigation(settings, str(path), "different-hash")
    assert not plugin._histories[("http://immich", "A")]["entries"]
    assert "does not match refresh metadata" in caplog.text


def test_snapshot_size_limit(tmp_path, caplog):
    plugin = ImageAlbum({"id": "image_album"})
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "A"}
    image = Image.new("RGB", (2, 2), "red")
    encoded = BytesIO()
    image.save(encoded, format="PNG")
    limit = 4 * 1024 * 1024
    data = encoded.getvalue() + b"\0" * (limit - len(encoded.getvalue()))
    path = tmp_path / "current.png"
    path.write_bytes(data)
    plugin.prepare_navigation(settings, str(path), compute_image_hash(image))
    state = plugin._histories[("http://immich", "A")]
    assert len(state["entries"][0]["snapshot"]) == limit

    path.write_bytes(data + b"\0")
    other = {**settings, "album": "B"}
    plugin.prepare_navigation(other, str(path), compute_image_hash(image))
    assert not plugin._histories[("http://immich", "B")]["entries"]
    assert "too large" in caplog.text


def test_history_limits_photos_and_evicts_least_recent_album(monkeypatch):
    ids = iter(str(number) for number in range(55))
    monkeypatch.setattr(ImmichProvider, "get_image", lambda *args, **kwargs: (
        Image.new("RGB", (2, 2)), next(ids)
    ))
    plugin = ImageAlbum({"id": "image_album"})
    config = Mock()
    config.get_config.return_value = "horizontal"
    config.get_resolution.return_value = (2, 2)
    config.load_env_key.return_value = "key"
    settings = {"albumProvider": "Immich", "url": "http://immich", "album": "A"}
    for _ in range(51):
        plugin.generate_image(settings, config).close()
    entries = plugin._histories[("http://immich", "A")]["entries"]
    assert len(entries) == 50
    assert entries[0]["asset_id"] == "1"
    for album in ("B", "C", "D", "E"):
        plugin.generate_image({**settings, "album": album}, config).close()
    assert len(plugin._histories) == 4
    assert ("http://immich", "A") not in plugin._histories
