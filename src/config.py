import os
import json
import logging
import shutil
import tempfile
import threading
from dotenv import load_dotenv
from model import PlaylistManager, RefreshInfo

logger = logging.getLogger(__name__)

class Config:
    # Base path for the project directory
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

    # File paths relative to the script's directory
    config_file = os.path.join(BASE_DIR, "config", "device.json")

    # File path for storing the current image being displayed
    current_image_file = os.path.join(BASE_DIR, "static", "images", "current_image.png")

    # Directory path for storing plugin instance images
    plugin_image_dir = os.path.join(BASE_DIR, "static", "images", "plugins")

    def __init__(self):
        self._write_lock = threading.RLock()
        self.config = self.read_config()
        self.plugins_list = self.read_plugins_list()
        self.playlist_manager = self.load_playlist_manager()
        self.refresh_info = self.load_refresh_info()

    def read_config(self):
        """Reads the device config JSON file and returns it as a dictionary."""
        logger.debug(f"Reading device config from {self.config_file}")
        try:
            with open(self.config_file) as f:
                config = json.load(f)
            if not isinstance(config, dict):
                raise ValueError("Device configuration must be a JSON object")
        except (json.JSONDecodeError, ValueError) as error:
            logger.error("Invalid device configuration %s: %s", self.config_file, error)
            self._preserve_invalid_config()
            backup = self.config_file + ".bak"
            try:
                with open(backup) as f:
                    config = json.load(f)
                if not isinstance(config, dict):
                    raise ValueError("Backup must be a JSON object")
                logger.warning("Using device configuration backup %s", backup)
            except (OSError, json.JSONDecodeError, ValueError) as backup_error:
                defaults = os.path.join(os.path.realpath(self.BASE_DIR), "..", "install", "config_base", "device.json")
                logger.error("Cannot use configuration backup %s: %s; loading defaults from %s",
                             backup, backup_error, defaults)
                with open(defaults) as f:
                    config = json.load(f)

        logger.debug("Loaded config:\n%s", json.dumps(config, indent=3))

        return config

    def _preserve_invalid_config(self):
        directory = os.path.dirname(os.path.abspath(self.config_file))
        with open(self.config_file, "rb") as source:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=directory,
                prefix=os.path.basename(self.config_file) + ".corrupt-", delete=False
            ) as saved:
                try:
                    shutil.copyfileobj(source, saved)
                    saved.flush()
                    os.fsync(saved.fileno())
                except Exception:
                    os.unlink(saved.name)
                    raise
        logger.error("Preserved invalid device configuration at %s", saved.name)

    def read_plugins_list(self):
        """Reads the plugin-info.json config JSON from each plugin folder. Excludes the base plugin."""
        # Iterate over all plugin folders
        plugins_list = []
        for plugin in sorted(os.listdir(os.path.join(self.BASE_DIR, "plugins"))):
            plugin_path = os.path.join(self.BASE_DIR, "plugins", plugin)
            if os.path.isdir(plugin_path) and plugin != "__pycache__":
                # Check if the plugin-info.json file exists
                plugin_info_file = os.path.join(plugin_path, "plugin-info.json")
                if os.path.isfile(plugin_info_file):
                    logger.debug(f"Reading plugin info from {plugin_info_file}")
                    with open(plugin_info_file) as f:
                        plugin_info = json.load(f)
                    plugins_list.append(plugin_info)

        return plugins_list

    def write_config(self):
        """Updates the cached config from the model objects and writes to the config file."""
        logger.debug(f"Writing device config to {self.config_file}")
        with self._write_lock:
            self.update_value("playlist_config", self.playlist_manager.to_dict())
            self.update_value("refresh_info", self.refresh_info.to_dict())
            try:
                with open(self.config_file) as existing:
                    previous = json.load(existing)
                if isinstance(previous, dict):
                    self._atomic_write(self.config_file + ".bak", previous)
            except (FileNotFoundError, json.JSONDecodeError):
                logger.warning("No valid existing configuration to back up")
            self._atomic_write(self.config_file, self.config)

    def _atomic_write(self, path, data):
        directory = os.path.dirname(os.path.abspath(path))
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as outfile:
                temp_path = outfile.name
                if os.path.exists(path):
                    os.fchmod(outfile.fileno(), os.stat(path).st_mode & 0o777)
                json.dump(data, outfile, indent=4)
                outfile.flush()
                os.fsync(outfile.fileno())
            os.replace(temp_path, path)
        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)

    def get_config(self, key=None, default={}):
        """Gets the value of a specific configuration key or returns the entire config if none provided."""
        if key is not None:
            return self.config.get(key, default)
        return self.config

    def get_plugins(self):
        """Returns the list of plugin configurations, sorted by custom order if set."""
        plugin_order = self.config.get('plugin_order', [])

        if not plugin_order:
            return self.plugins_list

        # Create a dict for quick lookup
        plugins_dict = {p['id']: p for p in self.plugins_list}

        # Build ordered list
        ordered = []
        for plugin_id in plugin_order:
            if plugin_id in plugins_dict:
                ordered.append(plugins_dict.pop(plugin_id))

        # Append any remaining plugins not in the order (new plugins)
        ordered.extend(plugins_dict.values())

        return ordered

    def set_plugin_order(self, order):
        """Sets the custom plugin display order."""
        self.update_value('plugin_order', order, write=True)

    def get_plugin(self, plugin_id):
        """Finds and returns a plugin config by its ID."""
        return next((plugin for plugin in self.plugins_list if plugin['id'] == plugin_id), None)

    def get_resolution(self):
        """Returns the display resolution as a tuple (width, height) from the configuration."""
        resolution = self.get_config("resolution")
        width, height = resolution
        return (int(width), int(height))

    def update_config(self, config):
        """Updates the config with the new values provided and writes to the config file."""
        self.config.update(config)
        self.write_config()

    def update_value(self, key, value, write=False):
        """Updates a specific key in the configuration with a new value and optionally writes it to the config file."""
        self.config[key] = value
        if write:
            self.write_config()

    def load_env_key(self, key):
        """Loads an environment variable using dotenv and returns its value."""
        load_dotenv(override=True)
        return os.getenv(key)

    def load_playlist_manager(self):
        """Loads the playlist manager object from the config."""
        playlist_manager = PlaylistManager.from_dict(self.get_config("playlist_config"))
        if not playlist_manager.playlists:
            playlist_manager.add_default_playlist()
        return playlist_manager

    def load_refresh_info(self):
        """Loads the refresh information from the config."""
        return RefreshInfo.from_dict(self.get_config("refresh_info"))

    def get_playlist_manager(self):
        """Returns the playlist manager."""
        return self.playlist_manager

    def get_refresh_info(self):
        """Returns the refresh information."""
        return self.refresh_info
