import threading
import time
import os
import logging
import tempfile
import psutil
import pytz
from datetime import datetime, timedelta, timezone
from plugins.plugin_registry import get_plugin_instance
from utils.image_utils import compute_image_hash
from utils.time_utils import parse_photo_interval_minutes
from model import RefreshInfo, PlaylistManager
from PIL import Image

logger = logging.getLogger(__name__)


class ManualRequest:
    def __init__(self, action):
        self.action = action
        self.done = threading.Event()
        self.exception = None


class RefreshTask:
    """Handles the logic for refreshing the display using a background thread."""

    def __init__(self, device_config, display_manager):
        self.device_config = device_config
        self.display_manager = display_manager

        self.thread = None
        self.lock = threading.Lock()
        self.condition = threading.Condition(self.lock)
        self.running = False
        self.manual_update_request = None
        self.button_request = None

        self.refresh_event = threading.Event()
        self.refresh_event.set()
        self.refresh_result = {}
        self.schedule_start = None
        self.retry_after = {"rotation": None, "photo": None}
        self.invalid_photo_intervals = set()

    def start(self):
        """Starts the background thread for refreshing the display."""
        if not self.thread or not self.thread.is_alive():
            logger.info("Starting refresh task")
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.running = True
            self.thread.start()

    def stop(self):
        """Stops the refresh task by notifying the background thread to exit."""
        with self.condition:
            self.running = False
            if self.manual_update_request:
                self.manual_update_request.exception = RuntimeError("Refresh task stopped before the request was processed")
                self.manual_update_request.done.set()
                self.manual_update_request = None
            self.condition.notify_all()  # Wake the thread to let it exit
        if self.thread:
            logger.info("Stopping refresh task")
            self.thread.join()

    def _run(self):
        """Run manual requests and the independent playlist and photo schedules."""
        while True:
            manual_request = None
            scheduled_kind = None
            processing_button = False
            try:
                with self.condition:
                    while self.running:
                        playlist_manager = self.device_config.get_playlist_manager()
                        latest_refresh = self.device_config.get_refresh_info()
                        current_dt = self._get_current_datetime()
                        if self.schedule_start is None:
                            self.schedule_start = current_dt
                        if self.manual_update_request or self.button_request:
                            break
                        deadlines = self._deadlines(playlist_manager, latest_refresh, current_dt)
                        scheduled_kind = min(deadlines, key=deadlines.get)
                        wait_seconds = (deadlines[scheduled_kind] - current_dt).total_seconds()
                        if wait_seconds <= 0:
                            break
                        scheduled_kind = None
                        self.condition.wait(timeout=wait_seconds)

                    if not self.running:
                        break
                    self.refresh_result = {}
                    self.refresh_event.clear()

                    refresh_action = None
                    if self.manual_update_request:
                        # handle immediate update request
                        logger.info("Manual update requested")
                        manual_request = self.manual_update_request
                        refresh_action = manual_request.action
                        self.manual_update_request = None
                        self.condition.notify_all()
                    elif self.button_request:
                        processing_button = True
                        button_action = self.button_request
                        self.button_request = None
                        refresh_action = self._button_refresh(button_action, playlist_manager, latest_refresh, current_dt)
                    elif scheduled_kind == "rotation":
                        if self.device_config.get_config("log_system_stats"):
                            self.log_system_stats()
                        logger.info(f"Running interval refresh check. | current_time: {current_dt.strftime('%Y-%m-%d %H:%M:%S')}")
                        playlist, plugin_instance = self._determine_next_plugin(playlist_manager, latest_refresh, current_dt)
                        if plugin_instance:
                            photo_due = (deadlines.get("photo") is not None and
                                         deadlines["photo"] <= current_dt and
                                         playlist.name == latest_refresh.playlist and
                                         plugin_instance.plugin_id == latest_refresh.plugin_id and
                                         plugin_instance.name == latest_refresh.plugin_instance)
                            refresh_action = PlaylistRefresh(
                                playlist, plugin_instance, force=photo_due,
                                photo_direction="new" if photo_due else None,
                                photo_current_hash=latest_refresh.image_hash if photo_due else None,
                                playlist_index=playlist.plugins.index(plugin_instance)
                            )
                        else:
                            self.retry_after["rotation"] = current_dt + timedelta(seconds=60)
                    elif scheduled_kind == "photo":
                        playlist = playlist_manager.get_playlist(latest_refresh.playlist)
                        instance = playlist.find_plugin(latest_refresh.plugin_id, latest_refresh.plugin_instance)
                        refresh_action = PlaylistRefresh(playlist, instance, force=True, photo_direction="new",
                                                         photo_current_hash=latest_refresh.image_hash)

                    if refresh_action:
                        plugin_config = self.device_config.get_plugin(refresh_action.get_plugin_id())
                        if plugin_config is None:
                            raise ValueError(f"Plugin config not found for '{refresh_action.get_plugin_id()}'.")
                        plugin = get_plugin_instance(plugin_config)
                        snapshot = plugin.snapshot_navigation() if hasattr(plugin, "snapshot_navigation") else None
                        try:
                            image = refresh_action.execute(plugin, self.device_config, current_dt)
                            if image is None:
                                raise ValueError(f"Plugin '{refresh_action.get_plugin_id()}' returned no image")
                            try:
                                image_hash = compute_image_hash(image)
                                refresh_action.record_image_hash(plugin, image_hash)

                                refresh_info = refresh_action.get_refresh_info()
                                refresh_info.update({"refresh_time": current_dt.isoformat(), "image_hash": image_hash})
                                # check if image is the same as current image
                                if image_hash != latest_refresh.image_hash or getattr(refresh_action, "force_display", False):
                                    logger.info(f"Updating display. | refresh_info: {refresh_info}")
                                    self.display_manager.display_image(image, image_settings=plugin.config.get("image_settings", []))
                                else:
                                    logger.info(f"Image already displayed, skipping refresh. | refresh_info: {refresh_info}")
                                refresh_action.complete(current_dt)
                            finally:
                                image.close()
                        except Exception:
                            refresh_action.discard()
                            if snapshot is not None:
                                plugin.restore_navigation(snapshot)
                            raise
                        finally:
                            snapshot = None

                        completed_dt = self._get_current_datetime()
                        is_redisplay = isinstance(refresh_action, RedisplayRefresh)
                        changes_item = (manual_request is not None or
                                        isinstance(refresh_action, PlaylistRefresh) and
                                        (refresh_action.playlist_index is not None or not refresh_action.photo_direction) or
                                        is_redisplay)
                        same_cached_item = (
                            isinstance(refresh_action, PlaylistRefresh) and
                            refresh_action.plugin_instance.plugin_id == "image_album" and
                            refresh_action.playlist.name == latest_refresh.playlist and
                            refresh_action.plugin_instance.plugin_id == latest_refresh.plugin_id and
                            refresh_action.plugin_instance.name == latest_refresh.plugin_instance and
                            not refresh_action.photo_generated
                        )
                        refresh_info["rotation_time"] = (
                            completed_dt.isoformat() if changes_item else
                            latest_refresh.rotation_time or latest_refresh.refresh_time or self.schedule_start.isoformat()
                        )
                        refresh_info["photo_refresh_time"] = (
                            latest_refresh.photo_refresh_time or latest_refresh.refresh_time or completed_dt.isoformat()
                            if is_redisplay or same_cached_item else completed_dt.isoformat()
                        )
                        self.device_config.refresh_info = RefreshInfo(**refresh_info)
                        self.device_config.write_config()
                        self.retry_after["photo"] = None
                        if changes_item:
                            self.retry_after["rotation"] = None

            except Exception as e:
                logger.exception('Exception during refresh')
                self.refresh_result["exception"] = e  # Capture exception
                if scheduled_kind:
                    self.retry_after[scheduled_kind] = self._get_current_datetime() + timedelta(seconds=60)
                if manual_request is not None:
                    manual_request.exception = e
                if scheduled_kind is None and manual_request is None and not processing_button and self.running:
                    with self.condition:
                        if self.running and not self.manual_update_request and not self.button_request:
                            self.condition.wait(timeout=60)
            finally:
                if manual_request is not None:
                    manual_request.done.set()
                self.refresh_event.set()

    def _deadlines(self, manager, latest, current_dt):
        rotation_start = datetime.fromisoformat(latest.rotation_time or latest.refresh_time) if (
            latest.rotation_time or latest.refresh_time
        ) else self.schedule_start
        interval = self.device_config.get_config("plugin_cycle_interval_seconds", default=3600)
        rotation = rotation_start + timedelta(seconds=interval)
        if self.retry_after["rotation"]:
            rotation = max(rotation, self.retry_after["rotation"])
        deadlines = {"rotation": rotation}

        playlist = manager.get_playlist(latest.playlist) if latest.playlist else None
        instance = playlist.find_plugin(latest.plugin_id, latest.plugin_instance) if playlist else None
        active = manager.determine_active_playlist(current_dt)
        if not (instance and active is playlist and instance.plugin_id == "image_album" and
                instance.settings.get("albumProvider") == "Immich"):
            return deadlines
        value = instance.settings.get("photoIntervalMinutes")
        try:
            minutes = parse_photo_interval_minutes(value)
        except ValueError:
            key = (playlist.name, instance.name, str(value))
            if key not in self.invalid_photo_intervals:
                logger.error("Invalid photo interval for album %s: %r; automatic photo changes disabled", instance.name, value)
                self.invalid_photo_intervals.add(key)
            return deadlines
        if minutes is None:
            return deadlines
        photo_start = datetime.fromisoformat(latest.photo_refresh_time or latest.refresh_time) if (
            latest.photo_refresh_time or latest.refresh_time
        ) else self.schedule_start
        photo = photo_start + timedelta(minutes=minutes)
        if self.retry_after["photo"]:
            photo = max(photo, self.retry_after["photo"])
        deadlines["photo"] = photo
        return deadlines

    def manual_update(self, refresh_action):
        """Manually triggers an update for the specified plugin id and plugin settings by notifying the background process."""
        manual_request = ManualRequest(refresh_action)
        with self.condition:
            while self.manual_update_request is not None and self.running:
                self.condition.wait()
            if not self.running:
                raise RuntimeError("Background refresh task is not running")
            self.manual_update_request = manual_request
            self.condition.notify_all()

        manual_request.done.wait()
        if manual_request.exception is not None:
            raise manual_request.exception

    def request_button_action(self, action):
        """Queue one button action without waiting for an active refresh."""
        if not self.refresh_event.is_set() or not self.condition.acquire(timeout=0.1):
            logger.info("Dropping button action %s while refresh is busy", action)
            return False
        try:
            if not self.running or not self.refresh_event.is_set() or self.manual_update_request or self.button_request:
                logger.info("Dropping button action %s while refresh is unavailable", action)
                return False
            self.button_request = action
            self.refresh_event.clear()
            self.condition.notify_all()
            return True
        finally:
            self.condition.release()

    def _button_refresh(self, action, manager, latest, current_dt):
        playlist = manager.get_playlist(latest.playlist) if latest.playlist else None
        instance = playlist.find_plugin(latest.plugin_id, latest.plugin_instance) if playlist else None

        if action == "force_display":
            if not latest.plugin_id:
                logger.warning("Cannot redisplay: no plugin image has been displayed")
                return None
            return RedisplayRefresh(latest)

        if instance and instance.plugin_id == "image_album" and instance.settings.get("albumProvider") == "Immich":
            if action in ("new_photo", "previous", "next"):
                direction = {"new_photo": "new", "previous": "previous", "next": "next"}[action]
                return PlaylistRefresh(playlist, instance, force=True, photo_direction=direction,
                                       photo_current_hash=latest.image_hash)
        if action == "new_photo" and instance:
            return PlaylistRefresh(playlist, instance, force=True)

        if action in ("previous", "next", "next_plugin"):
            if not playlist:
                playlist = manager.determine_active_playlist(current_dt)
            if not playlist or not playlist.plugins:
                logger.warning("Cannot navigate: no playlist with items is available")
                return None
            if instance in playlist.plugins:
                index = playlist.plugins.index(instance)
            elif playlist.current_plugin_index is not None:
                index = playlist.current_plugin_index
            else:
                index = -1 if action != "previous" else 0
            offset = -1 if action == "previous" else 1
            target_index = (index + offset) % len(playlist.plugins)
            return PlaylistRefresh(playlist, playlist.plugins[target_index], playlist_index=target_index)

        logger.warning("Cannot perform button action %s for the current display", action)
        return None

    def signal_config_change(self):
        """Notify the background thread that config has changed (e.g., interval updated)."""
        if self.running:
            with self.condition:
                self.condition.notify_all()

    def _get_current_datetime(self):
        """Retrieves the current datetime based on the device's configured timezone."""
        tz_str = self.device_config.get_config("timezone", default="UTC")
        return datetime.now(pytz.timezone(tz_str))

    def _determine_next_plugin(self, playlist_manager, latest_refresh_info, current_dt):
        """Determines the next plugin to refresh based on the active playlist, plugin cycle interval, and current time."""
        playlist = playlist_manager.determine_active_playlist(current_dt)
        if not playlist:
            playlist_manager.active_playlist = None
            logger.info(f"No active playlist determined.")
            return None, None

        playlist_manager.active_playlist = playlist.name
        if not playlist.plugins:
            logger.info(f"Active playlist '{playlist.name}' has no plugins.")
            return None, None

        index = 0 if playlist.current_plugin_index is None else (playlist.current_plugin_index + 1) % len(playlist.plugins)
        plugin = playlist.plugins[index]
        logger.info(f"Determined next plugin. | active_playlist: {playlist.name} | plugin_instance: {plugin.name}")

        return playlist, plugin
    
    def log_system_stats(self):
        metrics = {
            'cpu_percent': psutil.cpu_percent(interval=1),
            'memory_percent': psutil.virtual_memory().percent,
            'disk_percent': psutil.disk_usage('/').percent,
            'load_avg_1_5_15': os.getloadavg(),
            'swap_percent': psutil.swap_memory().percent,
            'net_io': {
                'bytes_sent': psutil.net_io_counters().bytes_sent,
                'bytes_recv': psutil.net_io_counters().bytes_recv
            }
        }

        logger.info(f"System Stats: {metrics}")

class RefreshAction:
    """Base class for a refresh action. Subclasses should override the methods below."""
    
    def refresh(self, plugin, device_config, current_dt):
        """Perform a refresh operation and return the updated image."""
        raise NotImplementedError("Subclasses must implement the refresh method.")
    
    def get_refresh_info(self):
        """Return refresh metadata as a dictionary."""
        raise NotImplementedError("Subclasses must implement the get_refresh_info method.")
    
    def get_plugin_id(self):
        """Return the plugin ID associated with this refresh."""
        raise NotImplementedError("Subclasses must implement the get_plugin_id method.")

    def complete(self, current_dt):
        pass

    def discard(self):
        pass

    def record_image_hash(self, plugin, image_hash):
        pass

class ManualRefresh(RefreshAction):
    """Performs a manual refresh based on a plugin's ID and its associated settings.
    
    Attributes:
        plugin_id (str): The ID of the plugin to refresh.
        plugin_settings (dict): The settings for the manual refresh.
    """

    def __init__(self, plugin_id: str, plugin_settings: dict):
        self.plugin_id = plugin_id
        self.plugin_settings = plugin_settings

    def execute(self, plugin, device_config, current_dt: datetime):
        """Performs a manual refresh using the stored plugin ID and settings."""
        return plugin.generate_image(self.plugin_settings, device_config)

    def get_refresh_info(self):
        """Return refresh metadata as a dictionary."""
        return {"refresh_type": "Manual Update", "plugin_id": self.plugin_id}

    def get_plugin_id(self):
        """Return the plugin ID associated with this refresh."""
        return self.plugin_id

    def record_image_hash(self, plugin, image_hash):
        if self.plugin_id == "image_album":
            plugin.record_image_hash(image_hash)

class RedisplayRefresh(RefreshAction):
    """Re-send the currently displayed image without regenerating it."""

    force_display = True

    def __init__(self, refresh_info):
        self.refresh_info = refresh_info.to_dict()

    def get_plugin_id(self):
        return self.refresh_info["plugin_id"]

    def get_refresh_info(self):
        return self.refresh_info.copy()

    def execute(self, plugin, device_config, current_dt):
        with Image.open(device_config.current_image_file) as image:
            return image.copy()


class PlaylistRefresh(RefreshAction):
    """Performs a refresh using a plugin instance within a playlist context.

    Attributes:
        playlist: The playlist object associated with the refresh.
        plugin_instance: The plugin instance to refresh.
    """

    def __init__(self, playlist, plugin_instance, force=False, photo_direction=None, playlist_index=None,
                 photo_current_hash=None):
        self.playlist = playlist
        self.plugin_instance = plugin_instance
        self.force = force
        self.photo_direction = photo_direction
        self.photo_current_hash = photo_current_hash
        self.photo_generated = False
        self.playlist_index = playlist_index
        self.pending_image_path = None
        self.plugin_image_path = None

    def get_refresh_info(self):
        """Return refresh metadata as a dictionary."""
        return {
            "refresh_type": "Playlist",
            "playlist": self.playlist.name,
            "plugin_id": self.plugin_instance.plugin_id,
            "plugin_instance": self.plugin_instance.name
        }

    def get_plugin_id(self):
        """Return the plugin ID associated with this refresh."""
        return self.plugin_instance.plugin_id

    def execute(self, plugin, device_config, current_dt: datetime):
        """Performs a refresh for the specified plugin instance within its playlist context."""
        # Determine the file path for the plugin's image
        self.plugin_image_path = os.path.join(device_config.plugin_image_dir, self.plugin_instance.get_image_path())

        # Check if a refresh is needed based on the plugin instance's criteria
        if self.plugin_instance.should_refresh(current_dt) or self.force:
            logger.info(f"Refreshing plugin instance. | plugin_instance: '{self.plugin_instance.name}'") 
            # Generate a new image
            if self.photo_direction:
                plugin.prepare_navigation(self.plugin_instance.settings, device_config.current_image_file,
                                          self.photo_current_hash)
                image = plugin.navigate_image(self.plugin_instance.settings, device_config, self.photo_direction)
            else:
                image = plugin.generate_image(self.plugin_instance.settings, device_config)
            self.photo_generated = self.plugin_instance.plugin_id == "image_album"
            try:
                with tempfile.NamedTemporaryFile(dir=device_config.plugin_image_dir, suffix=".png", delete=False) as pending:
                    self.pending_image_path = pending.name
                    image.save(pending, format="PNG")
            except Exception:
                image.close()
                raise
        else:
            logger.info(f"Not time to refresh plugin instance, using latest image. | plugin_instance: {self.plugin_instance.name}.")
            # Load the existing image from disk
            with Image.open(self.plugin_image_path) as img:
                image = img.copy()

        return image

    def record_image_hash(self, plugin, image_hash):
        if self.photo_generated:
            plugin.record_image_hash(image_hash)

    def complete(self, current_dt):
        if self.pending_image_path:
            os.replace(self.pending_image_path, self.plugin_image_path)
            self.pending_image_path = None
            self.plugin_instance.latest_refresh_time = current_dt.isoformat()
        if self.playlist_index is not None:
            self.playlist.current_plugin_index = self.playlist_index

    def discard(self):
        if self.pending_image_path and os.path.exists(self.pending_image_path):
            os.unlink(self.pending_image_path)
        self.pending_image_path = None