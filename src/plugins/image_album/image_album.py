import logging
from collections import OrderedDict
from copy import deepcopy
from io import BytesIO
from random import choice

from PIL import Image, ImageColor, ImageOps
from utils.http_client import get_http_session
from plugins.base_plugin.base_plugin import BasePlugin
from utils.image_utils import compute_image_hash, pad_image_blur

logger = logging.getLogger(__name__)


class ImmichProvider:
    # Ordered from newest to oldest.  The first URL that answers 200 to a HEAD
    # request is stored in _preview_url_template and reused for all subsequent
    # asset fetches so we only pay the probe cost once per provider lifetime.
    #
    # Current Immich API (viewAsset operationId):
    #   GET /api/assets/{id}/thumbnail?size=preview
    # Older versions (no size param, returns preview JPEG by default):
    #   GET /api/assets/{id}/thumbnail
    _PREVIEW_URL_TEMPLATES = [
        "{base}/api/assets/{id}/thumbnail?size=preview",  # Immich current API
        "{base}/api/assets/{id}/thumbnail",               # Immich older (no size param)
    ]

    def __init__(self, base_url: str, key: str, image_loader):
        self.base_url = base_url
        self.key = key
        self.headers = {"x-api-key": self.key}
        self.image_loader = image_loader
        self.session = get_http_session()
        self._preview_url_template: str | None = None

    def _resolve_preview_url(self, asset_id: str) -> str:
        """
        Return the best available preview URL for *asset_id*.

        On the first call we probe the server with HEAD requests to find which
        endpoint it supports, then cache the template so subsequent calls skip
        the probe entirely.
        """
        if self._preview_url_template is None:
            for template in self._PREVIEW_URL_TEMPLATES:
                url = template.format(base=self.base_url, id=asset_id)
                try:
                    # Use streaming GET so we only read the response headers and
                    # status code without downloading the image body.
                    # HEAD is not reliably supported by Immich on these endpoints.
                    with self.session.get(url, headers=self.headers, timeout=10, stream=True) as response:
                        if response.status_code == 200:
                            self._preview_url_template = template
                            logger.info(f"Immich preview endpoint resolved: {template}")
                            return url
                        logger.debug(f"GET (probe) {url} → {response.status_code}, trying next")
                except Exception as e:
                    logger.debug(f"GET (probe) {url} failed: {e}, trying next")

            # All preview endpoints failed — log a warning and fall back to the
            # original.  This avoids a hard failure but may be slow/large.
            logger.warning(
                "No preview endpoint responded 200; falling back to /original. "
                "Consider upgrading Immich or checking API key permissions."
            )
            self._preview_url_template = "{base}/api/assets/{id}/original"

        return self._preview_url_template.format(base=self.base_url, id=asset_id)

    def get_album_id(self, album: str) -> str:
        logger.debug(f"Fetching albums from {self.base_url}")
        with self.session.get(f"{self.base_url}/api/albums", headers=self.headers, timeout=30) as response:
            response.raise_for_status()
            albums = response.json()

        matching_albums = [a for a in albums if a["albumName"] == album]
        if not matching_albums:
            raise RuntimeError(f"Album '{album}' not found.")

        return matching_albums[0]["id"]

    def get_assets(self, album_id: str) -> list[dict]:
        """Fetch image assets from album.

        Immich v3 removed the `assets` field from GET /api/albums/{id}.
        Use POST /api/search/metadata with albumIds filter instead, falling back
        to the album detail endpoint for older versions.
        """
        # Immich v3+: assets no longer embedded in album response
        logger.debug(f"Fetching assets for album {album_id} via search/metadata")
        with self.session.post(
            f"{self.base_url}/api/search/metadata",
            headers=self.headers,
            json={"albumIds": [album_id], "type": "IMAGE", "withExif": False},
            timeout=30,
        ) as response:
            if response.status_code == 200:
                search_data = response.json() or {}
                items = search_data.get("assets", {}).get("items", [])
                logger.debug(f"Search API found {len(items)} image assets")
                if items:
                    return items

        # Fallback: older Immich versions embed assets in album detail
        logger.debug(f"Search API empty/failed, falling back to /api/albums/{album_id}")
        with self.session.get(
            f"{self.base_url}/api/albums/{album_id}",
            headers=self.headers,
            params={"withAssets": "true"},
            timeout=30,
        ) as response:
            response.raise_for_status()
            album_data = response.json()
        assets = album_data.get("assets", []) or []
        image_assets = [a for a in assets if a.get("type") in ("IMAGE", "image", "photo")]
        logger.debug(f"Album detail found {len(image_assets)} image assets ({len(assets)} total)")
        return image_assets

    def get_image(self, album: str, dimensions: tuple[int, int], resize: bool = True,
                  asset_id: str | None = None, exclude_id: str | None = None):
        """
        Get a random image from the album.

        Args:
            album: Album name
            dimensions: Target dimensions (width, height)
            resize: Whether to let loader resize (False when padding will be applied)
            asset_id: Previously selected asset to reload, if navigating history.
            exclude_id: Avoid immediately selecting this asset when possible.

        Returns:
            A pair of (image, asset ID), or (None, None) on error.
        """
        if asset_id is None:
            try:
                album_id = self.get_album_id(album)
                assets = self.get_assets(album_id)
                if not assets:
                    logger.error(f"No assets found in album '{album}'")
                    return None, None
                alternatives = [asset for asset in assets if asset["id"] != exclude_id]
                asset_id = choice(alternatives or assets)["id"]
            except Exception:
                logger.exception("Error retrieving album data from %s", self.base_url)
                return None, None
        asset_url = self._resolve_preview_url(asset_id)

        logger.info(f"Selected random asset: {asset_id}")
        logger.debug(f"Downloading from: {asset_url}")

        # Use adaptive image loader for memory-efficient processing
        # Let loader resize when requested (when no padding will be applied)
        img = self.image_loader.from_url(
            asset_url,
            dimensions,
            timeout_ms=40000,
            resize=resize,
            headers=self.headers
        )

        if not img:
            logger.error(f"Failed to load image {asset_id} from Immich")
            return None, None

        logger.info(f"Successfully loaded image: {img.size[0]}x{img.size[1]}")
        return img, asset_id


class ImageAlbum(BasePlugin):
    HISTORY_LIMIT = 50
    ALBUM_HISTORY_LIMIT = 4
    SNAPSHOT_SIZE_LIMIT = 4 * 1024 * 1024

    def __init__(self, config, **dependencies):
        super().__init__(config, **dependencies)
        self._history_key = None
        self._histories = OrderedDict()

    def snapshot_navigation(self):
        return self._history_key, deepcopy(self._histories)

    def restore_navigation(self, snapshot):
        self._history_key, self._histories = snapshot

    def _select_history(self, settings):
        key = (settings.get("url"), settings.get("album"))
        if key not in self._histories:
            if len(self._histories) >= self.ALBUM_HISTORY_LIMIT:
                self._histories.popitem(last=False)
            self._histories[key] = {"entries": [], "index": -1}
        self._histories.move_to_end(key)
        self._history_key = key
        return self._histories[key]

    def prepare_navigation(self, settings, current_image_file, expected_hash):
        """Align history with the image actually displayed before navigating."""
        state = self._select_history(settings)
        entries = state["entries"]
        if expected_hash:
            if state["index"] >= 0 and entries[state["index"]]["hash"] == expected_hash:
                return
            for index in range(len(entries) - 1, -1, -1):
                if entries[index]["hash"] == expected_hash:
                    state["index"] = index
                    return

        try:
            with open(current_image_file, "rb") as current:
                data = current.read(self.SNAPSHOT_SIZE_LIMIT + 1)
            if len(data) > self.SNAPSHOT_SIZE_LIMIT:
                logger.warning("Current photo is too large to keep in navigation history")
                return
            with Image.open(BytesIO(data)) as current:
                actual_hash = compute_image_hash(current)
            if expected_hash and actual_hash != expected_hash:
                logger.warning("Current photo does not match refresh metadata; cannot add it to history")
                return
        except (OSError, ValueError):
            logger.exception("Cannot read the current photo for navigation history")
            return

        entries = [entry for entry in entries if entry["snapshot"] is None]
        entries.append({"asset_id": None, "hash": actual_hash, "snapshot": data})
        state["entries"] = entries[-self.HISTORY_LIMIT:]
        state["index"] = len(state["entries"]) - 1

    def record_image_hash(self, image_hash):
        if self._history_key is not None:
            state = self._histories[self._history_key]
            state["entries"][state["index"]]["hash"] = image_hash

    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['api_key'] = {
            "required": True,
            "service": "Immich",
            "expected_key": "IMMICH_KEY"
        }
        return template_params

    def generate_image(self, settings, device_config):
        return self._generate_image(settings, device_config, "new")

    def navigate_image(self, settings, device_config, direction):
        return self._generate_image(settings, device_config, direction)

    def _generate_image(self, settings, device_config, direction):
        logger.info("=== Image Album Plugin: Starting image generation ===")

        orientation = device_config.get_config("orientation")
        dimensions = device_config.get_resolution()

        if orientation == "vertical":
            dimensions = dimensions[::-1]
            logger.debug(f"Vertical orientation detected, dimensions: {dimensions[0]}x{dimensions[1]}")

        img = None
        album_provider = settings.get("albumProvider")
        logger.info(f"Album provider: {album_provider}")

        # Check padding options to determine resize strategy
        use_padding = settings.get('padImage') == "true"
        background_option = settings.get('backgroundOption', 'blur')
        logger.debug(f"Settings: pad_image={use_padding}, background_option={background_option}")

        match album_provider:
            case "Immich":
                key = device_config.load_env_key("IMMICH_KEY")
                if not key:
                    logger.error("Immich API Key not configured")
                    raise RuntimeError("Immich API Key not configured.")

                url = settings.get('url')
                if not url:
                    logger.error("Immich URL not provided")
                    raise RuntimeError("Immich URL is required.")

                album = settings.get('album')
                if not album:
                    logger.error("Album name not provided")
                    raise RuntimeError("Album name is required.")

                logger.info(f"Immich URL: {url}")
                logger.info(f"Album: {album}")

                state = self._select_history(settings)
                entries = state["entries"]
                history_index = state["index"]

                target_index = None
                if direction == "previous":
                    if history_index <= 0:
                        raise RuntimeError("No previous photo in this session's history")
                    target_index = history_index - 1
                elif direction == "next" and history_index + 1 < len(entries):
                    target_index = history_index + 1
                elif direction not in ("new", "next"):
                    raise ValueError(f"Unknown photo navigation direction: {direction}")

                selected = entries[target_index] if target_index is not None else None
                selected_id = selected["asset_id"] if selected else None
                current_id = entries[history_index]["asset_id"] if history_index >= 0 else None
                from_snapshot = selected is not None and selected["snapshot"] is not None
                if from_snapshot:
                    with Image.open(BytesIO(selected["snapshot"])) as saved:
                        img = saved.copy()
                else:
                    provider = ImmichProvider(url, key, self.image_loader)
                    img, selected_id = provider.get_image(album, dimensions, resize=not use_padding,
                                                          asset_id=selected_id, exclude_id=current_id)

                if not img:
                    logger.error("Failed to retrieve image from Immich")
                    raise RuntimeError("Failed to load image, please check logs.")
            case _:
                logger.error(f"Unknown album provider: {album_provider}")
                raise RuntimeError(f"Unsupported album provider: {album_provider}")

        if img is None:
            logger.error("Image is None after provider processing")
            raise RuntimeError("Failed to load image, please check logs.")

        # Apply padding if requested (image was loaded at full size)
        if use_padding and not from_snapshot:
            logger.debug(f"Applying padding with {background_option} background")
            if background_option == "blur":
                img = pad_image_blur(img, dimensions)
            else:
                background_color = ImageColor.getcolor(
                    settings.get('backgroundColor') or "white",
                    img.mode
                )
                img = ImageOps.pad(img, dimensions, color=background_color, method=Image.Resampling.LANCZOS)
        # else: loader already resized to fit with proper aspect ratio

        if target_index is None:
            entries = entries[:history_index + 1]
            entries.append({"asset_id": selected_id, "hash": None, "snapshot": None})
            state["entries"] = entries[-self.HISTORY_LIMIT:]
            state["index"] = len(state["entries"]) - 1
        else:
            state["index"] = target_index

        logger.info("=== Image Album Plugin: Image generation complete ===")
        return img
