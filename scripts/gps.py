"""Read signed latitude and longitude from the original photo's EXIF."""
import math

from PIL import Image, ExifTags
from pillow_heif import register_heif_opener

register_heif_opener()


def degrees(dms, reference, positive, negative):
    if isinstance(reference, bytes):
        reference = reference.decode("ascii").rstrip("\x00")
    if reference not in (positive, negative) or not isinstance(dms, (list, tuple)) or len(dms) != 3:
        raise ValueError("Invalid EXIF coordinate")
    whole, minutes, seconds = map(float, dms)
    if not all(math.isfinite(x) for x in (whole, minutes, seconds)) or whole < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise ValueError("Invalid EXIF degree/minute/second")
    result = whole + minutes / 60 + seconds / 3600
    return -result if reference == negative else result


def photo_coordinates(path):
    try:
        with Image.open(path) as photo:
            gps = photo.getexif().get_ifd(ExifTags.IFD.GPSInfo)
        lat = degrees(gps[2], gps[1], "N", "S")
        lon = degrees(gps[4], gps[3], "E", "W")
    except (OSError, ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError):
        return None
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return lat, lon
