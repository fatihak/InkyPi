import logging

logger = logging.getLogger(__name__)

def calculate_seconds(interval, unit):
    seconds = 5 * 60 # default to five minutes
    if unit == "minute":
        seconds = interval * 60
    elif unit == "hour":
        seconds = interval * 60 * 60
    elif unit == "day":
        seconds = interval * 60 * 60 * 24
    else:
        logger.warning(f"Unrecognized unit: {unit}, defaulting to 5 minutes")
    return seconds


def parse_photo_interval_minutes(value):
    if value in ("", None):
        return None
    if (not isinstance(value, (str, int)) or not str(value).isascii() or
            not str(value).isdigit() or not 1 <= int(value) <= 525600):
        raise ValueError("Photo interval must be a whole number between 1 and 525600 minutes")
    return int(value)