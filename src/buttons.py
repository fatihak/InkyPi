import logging

logger = logging.getLogger(__name__)

DEFAULT_PINS = {"A": 5, "B": 6, "C": 16, "D": 24}
DEFAULT_ACTIONS = {"A": "new_photo", "B": "previous", "C": "next", "D": "next_plugin"}
VALID_ACTIONS = {"new_photo", "previous", "next", "next_plugin", "force_display", "none"}


class ButtonHandler:
    def __init__(self, config, refresh_task):
        self.config = config
        self.refresh_task = refresh_task
        self.buttons = []
        self.pin_factory = None

    def start(self):
        if not isinstance(self.config, dict):
            logger.error("Button configuration must be an object; buttons disabled")
            return
        enabled = self.config.get("enabled", False)
        if not isinstance(enabled, bool):
            logger.error("Button enabled setting must be a boolean; buttons disabled")
            return
        if not enabled:
            return

        try:
            pins = {**DEFAULT_PINS, **self.config.get("pins", {})}
            actions = {**DEFAULT_ACTIONS, **self.config.get("actions", {})}
            if set(pins) != set(DEFAULT_PINS) or set(actions) != set(DEFAULT_ACTIONS):
                raise ValueError("Button pins and actions must use only A, B, C and D")
            if any(type(pin) is not int or pin < 0 for pin in pins.values()) or len(set(pins.values())) != len(pins):
                raise ValueError("Button pins must be distinct non-negative BCM GPIO numbers")
            if any(action not in VALID_ACTIONS for action in actions.values()):
                raise ValueError("Unsupported button action")

            from gpiozero import Button
            from gpiozero.pins.lgpio import LGPIOFactory

            self.pin_factory = LGPIOFactory()
            for name in DEFAULT_PINS:
                if actions[name] == "none":
                    continue
                button = Button(pins[name], pull_up=True, bounce_time=0.075, pin_factory=self.pin_factory)
                self.buttons.append(button)
                button.when_pressed = self._callback(actions[name])
            logger.info("Hardware buttons enabled")
        except Exception:
            logger.exception("Unable to initialize hardware buttons; buttons disabled")
            self.stop()

    def _callback(self, action):
        def pressed():
            self.refresh_task.request_button_action(action)
        return pressed

    def stop(self):
        for button in self.buttons:
            try:
                button.close()
            except Exception:
                logger.exception("Unable to close hardware button")
        self.buttons.clear()
        if self.pin_factory is not None:
            try:
                self.pin_factory.close()
            except Exception:
                logger.exception("Unable to close GPIO pin factory")
            self.pin_factory = None
