"""Physical button support for the Pimoroni Inky Impression.

The four buttons on the back of the Inky Impression (A-D, top to bottom) cycle
through the active playlist:

    A  next plugin in the playlist
    B  reframe the NASA picture on screen (cycles auto -> top -> centre ->
       bottom for that picture; does nothing when another plugin is showing)
    C  refresh the current plugin (fetches new data)
    D  random NASA Astronomy Picture of the Day from the past year

Behaviour can be changed in device.json (restart InkyPi afterwards):

    "buttons_enabled": true,                 # default: on when display_type is "inky"
    "button_actions": {"A": "next", "B": "apod_reframe", "C": "refresh", "D": "apod_random"},
    "button_pins":    {"A": 5, "B": 6, "C": 16, "D": 24}
    "button_hold_actions": {}                # optional: what holding a button 2 s does

Available actions: "next", "previous", "refresh", "first", "apod_random",
"apod_reframe", "none". "apod_reframe" only acts while the nasa_apod plugin is
on screen (as a hold action it falls back to the button's press action).
"apod_random" shows the nasa_apod plugin with a random picture from the past
year (it uses that plugin's settings from your playlist, if it is in one).
The buttons pull the pin to ground when pressed (active low). Pins follow
Pimoroni's own buttons example (5, 6, 16, 24). If one button does nothing on
your board, check its pin on pinout.xyz and override it in "button_pins"
(e.g. {"C": 25}).
"""

import logging
import os
import threading
import time
from datetime import timedelta

from refresh_task import ManualRefresh, PlaylistRefresh

logger = logging.getLogger(__name__)

DEFAULT_PINS = {"A": 5, "B": 6, "C": 16, "D": 24}
DEFAULT_ACTIONS = {"A": "next", "B": "apod_reframe", "C": "refresh", "D": "apod_random"}
DEFAULT_HOLD_ACTIONS = {}
ACTIONS = ("next", "previous", "refresh", "first", "apod_random", "apod_reframe", "none")
APOD_PLUGIN_ID = "nasa_apod"
DEBOUNCE_S = 0.3
HOLD_S = 2.0


class ButtonHandler:
    def __init__(self, device_config, refresh_task):
        self.device_config = device_config
        self.refresh_task = refresh_task

        pins = dict(DEFAULT_PINS)
        pins.update({k.upper(): int(v) for k, v in (device_config.get_config("button_pins", default=None) or {}).items()})
        actions = dict(DEFAULT_ACTIONS)
        actions.update({k.upper(): str(v).lower() for k, v in (device_config.get_config("button_actions", default=None) or {}).items()})
        for name, action in list(actions.items()):
            if action not in ACTIONS:
                logger.warning(f"Unknown action '{action}' for button {name}; ignoring that button.")
                actions[name] = "none"

        holds = dict(DEFAULT_HOLD_ACTIONS)
        holds.update({k.upper(): str(v).lower() for k, v in (device_config.get_config("button_hold_actions", default=None) or {}).items()})
        holds = {k: v for k, v in holds.items() if v in ACTIONS and v != "none"}

        self.pins = {name: pin for name, pin in pins.items() if actions.get(name, "none") != "none"}
        self.actions = actions
        self.hold_actions = holds
        self.busy = threading.Lock()
        self.last_press = 0.0
        self.thread = None

    # -- lifecycle -------------------------------------------------------------
    def start(self):
        if not self.pins:
            logger.info("All buttons are set to 'none'; button handler not started.")
            return
        self.thread = threading.Thread(target=self._run, name="buttons", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self._run_gpiod()
            return
        except ImportError:
            logger.info("gpiod not available, trying gpiozero for buttons.")
        except Exception:
            logger.exception("Button handler (gpiod) failed; trying gpiozero.")
        try:
            self._run_gpiozero()
        except ImportError:
            logger.error("No GPIO library available (gpiod or gpiozero); buttons disabled.")
        except Exception:
            logger.exception("Button handler (gpiozero) failed; buttons disabled.")

    def _run_gpiod(self):
        # Same approach as Pimoroni's own Inky buttons example (gpiod v2 +
        # gpiodevice, both installed with the inky library).
        import gpiod
        import gpiodevice
        from gpiod.line import Bias, Direction, Edge, Value

        chip = gpiodevice.find_chip_by_platform()
        settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP,
                                      edge_detection=Edge.FALLING,
                                      debounce_period=timedelta(milliseconds=20))
        offsets = {chip.line_offset_from_id(pin): name for name, pin in self.pins.items()}
        try:
            request = chip.request_lines(consumer="inkypi-buttons", config=dict.fromkeys(offsets, settings))
        except OSError:
            # some kernels reject hardware debounce; software debounce still applies
            settings = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP,
                                          edge_detection=Edge.FALLING)
            request = chip.request_lines(consumer="inkypi-buttons", config=dict.fromkeys(offsets, settings))
        logger.info(f"Buttons ready (gpiod): {self._describe()}")

        while True:
            if not request.wait_edge_events(timedelta(seconds=1)):
                continue
            for event in request.read_edge_events():
                name = offsets.get(event.line_offset)
                if name:
                    held = name in self.hold_actions and self._held(
                        lambda: request.get_value(event.line_offset) == Value.INACTIVE)
                    self._pressed(name, held)
            # drop presses that queued up while the display was refreshing
            while request.wait_edge_events(timedelta(0)):
                request.read_edge_events()

    def _run_gpiozero(self):
        from gpiozero import Button

        self._gz_buttons = []
        for name, pin in self.pins.items():
            b = Button(pin, pull_up=True, bounce_time=0.05)
            b.when_pressed = (lambda n=name, btn=b: threading.Thread(
                target=lambda: self._pressed(n, n in self.hold_actions and self._held(lambda: btn.is_pressed)),
                daemon=True).start())
            self._gz_buttons.append(b)
        logger.info(f"Buttons ready (gpiozero): {self._describe()}")
        threading.Event().wait()  # keep the thread (and buttons) alive

    def _describe(self):
        return ", ".join(f"{n}=GPIO{p}:{self.actions[n]}" + (f" (hold: {self.hold_actions[n]})" if n in self.hold_actions else "")
                         for n, p in sorted(self.pins.items()))

    @staticmethod
    def _held(is_down):
        """True if the button stays down for HOLD_S (checked until release)."""
        end = time.monotonic() + HOLD_S
        while time.monotonic() < end:
            try:
                if not is_down():
                    return False
            except Exception:
                return False
            time.sleep(0.05)
        return True

    # -- actions ---------------------------------------------------------------
    def _pressed(self, name, held=False):
        now = time.monotonic()
        if now - self.last_press < DEBOUNCE_S:
            return
        self.last_press = now
        if not self.busy.acquire(blocking=False):
            logger.info(f"Button {name} ignored: display is still updating.")
            return
        try:
            action = self.actions.get(name, "none")
            if held and name in self.hold_actions:
                hold = self.hold_actions[name]
                if hold != "apod_reframe" or self._apod_on_screen():
                    action = hold
                    logger.info(f"Button {name} held -> {action}")
                else:
                    logger.info(f"Button {name} held, but the NASA picture isn't on screen -> {action}")
            else:
                logger.info(f"Button {name} pressed -> {action}")
            self._do(action)
        except Exception:
            logger.exception(f"Button {name} action failed")
        finally:
            self.busy.release()

    def _do(self, action):
        if action == "apod_random":
            return self._apod_random()
        if action == "apod_reframe":
            if not self._apod_on_screen():
                logger.info("Reframe skipped: the NASA picture isn't on screen.")
                return
            return self._apod_random(reframe=True)
        playlist_manager = self.device_config.get_playlist_manager()
        now = self.refresh_task._get_current_datetime()

        with self.refresh_task.condition:
            playlist = playlist_manager.determine_active_playlist(now)
            if not playlist or not playlist.plugins:
                logger.info("No active playlist with plugins; nothing to show.")
                return
            playlist_manager.active_playlist = playlist.name
            count = len(playlist.plugins)
            index = playlist.current_plugin_index

            if action == "next":
                index = 0 if index is None else (index + 1) % count
            elif action == "previous":
                index = 0 if index is None else (index - 1) % count
            elif action == "first":
                index = 0
            elif action == "refresh":
                index = 0 if index is None else index % count
            playlist.current_plugin_index = index
            plugin_instance = playlist.plugins[index]

        logger.info(f"Showing '{plugin_instance.name}' ({index + 1}/{count}) from playlist '{playlist.name}'")
        # next/previous/first reuse a plugin's saved image when it is still
        # fresh (fast on a Pi Zero); refresh always regenerates, as does a
        # plugin that has never been drawn.
        saved = os.path.join(self.device_config.plugin_image_dir, plugin_instance.get_image_path())
        force = action == "refresh" or not os.path.exists(saved)
        self.refresh_task.manual_update(PlaylistRefresh(playlist, plugin_instance, force=force))


    def _apod_on_screen(self):
        try:
            return getattr(self.device_config.get_refresh_info(), "plugin_id", None) == APOD_PLUGIN_ID
        except Exception:
            return False

    def _apod_random(self, reframe=False):
        """Show the APOD plugin with a random picture from the past year, or
        (reframe=True) redraw the picture on screen at its next crop position."""
        playlist_manager = self.device_config.get_playlist_manager()
        now = self.refresh_task._get_current_datetime()
        settings = {}
        apod_playlist = apod_inst = None
        with self.refresh_task.condition:
            active = playlist_manager.determine_active_playlist(now)
            playlists = ([active] if active else []) + [p for p in playlist_manager.playlists if p is not active]
            for playlist in playlists:
                for i, inst in enumerate(playlist.plugins or []):
                    if inst.plugin_id == APOD_PLUGIN_ID:
                        settings = dict(inst.settings or {})
                        apod_playlist, apod_inst = playlist, inst
                        if playlist is active:
                            # continue the playlist from here on the next A/B press
                            playlist.current_plugin_index = i
                        break
                else:
                    continue
                break
        if not self.device_config.get_plugin(APOD_PLUGIN_ID):
            logger.warning(f"Button D: plugin '{APOD_PLUGIN_ID}' is not installed.")
            return
        if reframe:
            settings["reframe"] = "true"
            logger.info("Reframing the APOD on screen")
            # also store it as the playlist's saved APOD image, so cycling back
            # to the APOD shows the reframed version, not the old crop
            action = SavedManualRefresh(APOD_PLUGIN_ID, settings, apod_playlist, apod_inst)
        else:
            settings["random_last_year"] = "true"
            logger.info("Showing a random APOD from the past year")
            action = ManualRefresh(APOD_PLUGIN_ID, settings)
        self.refresh_task.manual_update(action)


class SavedManualRefresh(ManualRefresh):
    """A manual refresh whose image also replaces the playlist instance's
    saved image. InkyPi reuses that saved image when it cycles back to the
    plugin before its next scheduled refresh. The instance's refresh time is
    left alone, so scheduled downloads still happen on time."""

    def __init__(self, plugin_id, plugin_settings, playlist=None, plugin_instance=None):
        super().__init__(plugin_id, plugin_settings)
        self.playlist = playlist
        self.plugin_instance = plugin_instance

    def execute(self, plugin, device_config, current_dt):
        image = super().execute(plugin, device_config, current_dt)
        if self.plugin_instance is not None and image is not None:
            try:
                path = os.path.join(device_config.plugin_image_dir, self.plugin_instance.get_image_path())
                image.save(path)
                logger.info(f"Saved the reframed picture for playlist item '{self.plugin_instance.name}'")
            except Exception as e:
                logger.warning(f"Could not save the reframed picture for the playlist: {e}")
        return image

    def get_refresh_info(self):
        info = super().get_refresh_info()
        if self.plugin_instance is not None:
            info.update({"playlist": getattr(self.playlist, "name", None),
                         "plugin_instance": self.plugin_instance.name})
        return info


def start_buttons(device_config, refresh_task):
    """Start the button handler if enabled. Never raises."""
    try:
        # InkyPi's get_config returns {} (not None) for missing keys.
        enabled = device_config.get_config("buttons_enabled", default=None)
        if enabled is None or enabled == {}:
            enabled = device_config.get_config("display_type", default="inky") == "inky"
        elif isinstance(enabled, str):
            enabled = enabled.strip().lower() in ("1", "true", "yes", "on")
        if not enabled:
            logger.info("Buttons disabled.")
            return None
        handler = ButtonHandler(device_config, refresh_task)
        handler.start()
        return handler
    except Exception:
        logger.exception("Could not start button handler")
        return None
