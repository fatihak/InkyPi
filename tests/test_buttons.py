import sys
import threading
import types
from unittest.mock import Mock

from gpiozero.pins.mock import MockFactory

from buttons import ButtonHandler


def test_buttons_are_enabled_when_config_is_absent(monkeypatch):
    factory = MockFactory()
    monkeypatch.setitem(sys.modules, "gpiozero.pins.lgpio",
                        types.SimpleNamespace(LGPIOFactory=lambda: factory))
    refresh = Mock()
    called = threading.Event()
    refresh.request_button_action.side_effect = lambda action: called.set()
    handler = ButtonHandler({}, refresh)
    handler.start()
    try:
        assert [button.pin.info.name for button in handler.buttons] == [
            "GPIO5", "GPIO6", "GPIO16", "GPIO24"
        ]
        factory.pin(5).drive_low()
        assert called.wait(1)
        refresh.request_button_action.assert_called_once_with("new_photo")
    finally:
        handler.stop()


def test_buttons_can_be_explicitly_disabled(monkeypatch):
    factory = Mock()
    monkeypatch.setitem(sys.modules, "gpiozero.pins.lgpio",
                        types.SimpleNamespace(LGPIOFactory=factory))
    handler = ButtonHandler({"enabled": False}, Mock())
    handler.start()
    assert not handler.buttons
    factory.assert_not_called()


def test_buttons_use_configured_pins_and_dispatch(monkeypatch):
    factory = MockFactory()
    monkeypatch.setitem(sys.modules, "gpiozero.pins.lgpio",
                        types.SimpleNamespace(LGPIOFactory=lambda: factory))
    called = threading.Event()
    refresh = Mock()
    refresh.request_button_action.side_effect = lambda action: called.set()
    handler = ButtonHandler({"enabled": True, "pins": {"C": 25},
                             "actions": {"A": "force_display"}}, refresh)
    handler.start()
    try:
        assert len(handler.buttons) == 4
        assert handler.buttons[2].pin.info.name == "GPIO25"
        factory.pin(5).drive_low()
        assert called.wait(1)
        refresh.request_button_action.assert_called_once_with("force_display")
        assert handler.buttons[0].pin.bounce == 0.075
    finally:
        handler.stop()
    assert not handler.buttons


def test_gpio_error_does_not_escape(monkeypatch, caplog):
    def fail():
        raise OSError("no gpio access")

    monkeypatch.setitem(sys.modules, "gpiozero.pins.lgpio",
                        types.SimpleNamespace(LGPIOFactory=fail))
    handler = ButtonHandler({"enabled": True}, Mock())
    handler.start()
    assert not handler.buttons
    assert "Unable to initialize hardware buttons" in caplog.text


def test_duplicate_pins_are_rejected(caplog):
    handler = ButtonHandler({"enabled": True, "pins": {"C": 5}}, Mock())
    handler.start()
    assert not handler.buttons
    assert "distinct" in caplog.text


def test_missing_gpiozero_is_logged(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "gpiozero.pins.lgpio", None)
    handler = ButtonHandler({"enabled": True}, Mock())
    handler.start()
    assert not handler.buttons
    assert "Unable to initialize hardware buttons" in caplog.text
