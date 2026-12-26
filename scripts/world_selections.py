"""Pair each person's selected photos by capture day and position."""
from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt

import emoji

MAX_DISTANCE_KM = 1.0
PERSPECTIVES = ("partner", "self")


def capture_day(entry, fallback_timezone):
    if not entry["date"]:
        return None
    offset = entry.get("capture_offset_seconds")
    zone = fallback_timezone
    if isinstance(offset, int) and abs(offset) < 86400:
        zone = timezone(timedelta(seconds=offset))
    return datetime.fromisoformat(entry["date"]).astimezone(zone).date()


def selections(entry):
    chosen = {
        item["author_style"] for item in entry["reactions"]
        if item.get("emoji_encoded")
    }
    chosen.update(
        item["author_style"] for item in entry["comments"] if emoji.emoji_list(item["text"])
    )
    return {
        role: [
            item["text"] for item in entry["comments"]
            if item["author_style"] == role and emoji.replace_emoji(item["text"], "").strip()
        ]
        for role in PERSPECTIVES if role in chosen
    }


def distance_km(a, b):
    lat_a, lon_a = map(radians, a)
    lat_b, lon_b = map(radians, b)
    half_chord = sin((lat_b - lat_a) / 2) ** 2 + cos(lat_a) * cos(lat_b) * sin((lon_b - lon_a) / 2) ** 2
    return 2 * 6371 * asin(min(1, sqrt(half_chord)))


def matched_groups(candidates):
    by_day = {}
    ordered = sorted(candidates, key=lambda p: (p["day"], p["entry"]["date"], p["entry"]["asset_id"]))
    for photo in ordered:
        groups = by_day.setdefault(photo["day"], [])
        for group in groups:
            if all(distance_km(photo["point"], other["point"]) <= MAX_DISTANCE_KM for other in group):
                group.append(photo)
                break
        else:
            groups.append([photo])
    return [
        group for groups in by_day.values() for group in groups
        if set(PERSPECTIVES) == {role for photo in group for role in photo["choices"]}
    ]
