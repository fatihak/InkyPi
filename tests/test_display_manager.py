from unittest.mock import Mock

import pytest
from PIL import Image

from display.display_manager import DisplayManager


def test_failed_display_preserves_current_image(tmp_path):
    current = tmp_path / "current.png"
    Image.new("RGB", (4, 4), "red").save(current)
    config = Mock()
    config.current_image_file = str(current)
    config.get_resolution.return_value = (4, 4)
    config.get_config.side_effect = lambda key: {
        "orientation": "horizontal", "inverted_image": False, "image_settings": {}
    }[key]
    manager = DisplayManager.__new__(DisplayManager)
    manager.device_config = config
    manager.display = Mock()
    manager.display.display_image.side_effect = RuntimeError("display failed")
    with pytest.raises(RuntimeError, match="display failed"):
        manager.display_image(Image.new("RGB", (4, 4), "blue"))
    with Image.open(current) as image:
        assert image.getpixel((0, 0)) == (255, 0, 0)
