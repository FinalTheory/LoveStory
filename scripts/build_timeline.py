"""Generate the responsive static timeline from cached iCloud sidecars."""
import argparse
import datetime as dt
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import stat
import uuid
import subprocess
import tempfile
from zoneinfo import ZoneInfo

from markdown_it import MarkdownIt
from PIL import Image, ImageOps
from gps import photo_coordinates
from world_selections import capture_day, matched_groups, selections

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "images"
TMP = ROOT / "tmp"
SITE = ROOT / "html"
TZ = ZoneInfo("America/Vancouver")
MEMORIES_PER_PAGE = 8


def escape(value):
    return html.escape(str(value), quote=True)


def local_date(iso):
    return dt.datetime.fromisoformat(iso).astimezone(TZ) if iso else None


def cache_path(entry, name):
    path = Path(name)
    if path.name != name or path.stem != entry["asset_id"]:
        raise ValueError(f"Invalid media path for {entry['asset_id']}")
    return IMAGES / path


def media_version(entry):
    return hashlib.sha256(json.dumps(entry["media_signatures"], sort_keys=True).encode()).hexdigest()[:16]


def media_stem(entry):
    key = hashlib.sha256(entry["asset_id"].encode()).hexdigest()
    return f"media-{key}-{media_version(entry)}"


def web_media(entry, stage):
    source = cache_path(entry, entry["media"])
    stem = media_stem(entry)
    poster = stem + ".jpg"
    is_video = entry["kind"] == "video"
    mp4 = stem + ".mp4" if entry["motion"] or is_video else None
    mov = stem + ".mov" if entry["motion"] else None

    def reuse(name):
        current = SITE / name
        if current.is_file():
            os.link(current, stage / name)
            return True
        return False

    if not reuse(poster):
        frame = source
        if source.suffix in {".heic", ".heif"}:
            # FFmpeg's tiled HEIF decoder supplies its own filter graph.
            frame = stage / "heif-frame.jpg"
            ffmpeg("-i", source, "-frames:v", 1, "-q:v", 2, frame)
        ffmpeg("-i", frame, "-frames:v", 1, "-vf", "scale='min(1400,iw)':-2", "-q:v", 3, stage / poster)
        if frame != source:
            frame.unlink()

    original = cache_path(entry, entry["motion"]) if mov else source
    if mov and not reuse(mov):
        shutil.copyfile(original, stage / mov)
    if mp4 and not reuse(mp4):
        ffmpeg("-i", original, "-vf", "scale='trunc(min(1080,iw)/2)*2':-2", "-c:v", "libx264", "-pix_fmt",
               "yuv420p", "-crf", 20, "-c:a", "aac", "-movflags", "+faststart", stage / mp4)
    with Image.open(stage / poster) as image:
        return poster, mp4, mov, image.size


def ffmpeg(*args):
    from imageio_ffmpeg import get_ffmpeg_exe
    subprocess.run([get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)], check=True)


def author_style(interaction):
    style = interaction.get("author_style")
    return style if style in {"self", "partner"} else "unknown"


def render_comment(comment):
    style = author_style(comment)
    when = local_date(comment["date"]) if style != "self" else None
    author = comment["author"]
    mark = "".join(part[0] for part in author.split()[:2]) or "·"
    date = f'<time datetime="{escape(comment["date"])}">{when:%m.%d}</time>' if when else ""
    return (
        f'<figure class="comment comment--{style}">'
        f'<figcaption><span class="monogram" aria-hidden="true">{escape(mark)}</span>'
        f'<span class="author">{escape(author)}</span>{date}</figcaption>'
        f'<blockquote>{escape(comment["text"])}</blockquote></figure>'
    )


def render_reactions(reactions):
    if not reactions:
        return ""
    badges = []
    for reaction in reactions:
        author = escape(reaction["author"])
        emoji = escape(reaction.get("emoji_encoded") or "♥")
        badges.append(f'<li class="reaction reaction--{author_style(reaction)}"><span>{emoji}</span> <span>{author}</span></li>')
    return '<ul class="reactions" aria-label="媒体表情回应">' + "".join(badges) + '</ul>'


def render_media(entry, stage):
    if not entry["media"]:
        return '<div class="media-unavailable">暂缺清晰预览</div>'
    poster, mp4, mov, (width, height) = web_media(entry, stage)
    dimensions = f'width="{width}" height="{height}"'
    visual = f'<img class="still" src="{poster}" alt="来自共享相册的照片" {dimensions} loading="lazy">'
    if mov:
        visual = (
            f'<div class="live-frame" data-photo="{poster}" data-video="{mp4}" data-motion="{mov}">'
            f'{visual}<div class="live-canvas" hidden aria-hidden="true"></div>'
            '<button type="button" class="live-trigger" aria-label="Play Live Photo">LIVE</button>'
            f'<video class="fallback" controls muted playsinline preload="none" poster="{poster}" hidden>'
            f'<source src="{mp4}" type="video/mp4"></video>'
            f'<noscript><a class="nojs" href="{mp4}">LIVE</a></noscript></div>'
        )
    elif mp4:
        visual = (f'<video class="still" controls muted playsinline preload="none" poster="{poster}" {dimensions}>'
                  f'<source src="{mp4}" type="video/mp4"></video>')
    return visual


def render_entry(entry, stage):
    date = local_date(entry["date"])
    visual = render_media(entry, stage)
    return (
        f'<article class="entry" id="memory-{escape(entry["asset_id"])}">'
        f'<time datetime="{escape(entry["date"] or "")}" class="date">'
        f'<span>{date:%Y / %m}</span><strong>{date:%d}</strong></time>' if date else
        f'<article class="entry" id="memory-{escape(entry["asset_id"])}"><span class="date">日期未记录</span>'
    ) + (
        f'<figure class="photo">{visual}</figure>'
        '<section class="notes" aria-label="媒体互动">'
        f'{"".join(render_comment(comment) for comment in entry["comments"])}'
        f'{render_reactions(entry["reactions"])}</section></article>'
    )


def read_sidecars():
    for path in IMAGES.glob("*.json"):
        try:
            uuid.UUID(path.stem)
        except ValueError:
            continue
        entry = json.loads(path.read_bytes())
        if entry["schema"] != 2 or entry["asset_id"] != path.stem:
            raise ValueError(f"Unexpected media sidecar: {path.name}")
        if entry["source_status"] == "active":
            for kind in ("comments", "reactions"):
                entry[kind] = [item for item in entry[kind] if item.get("scope") == "asset"]
            if entry["comments"] or entry["reactions"]:
                yield entry


def publish(stage, backup):
    if SITE.exists():
        SITE.replace(backup)
    try:
        stage.replace(SITE)
    except OSError:
        if backup.exists():
            backup.replace(SITE)
        raise


PAGES = (
    ("memories", "/"),
    ("world", "/our-world.html"),
    ("list", "/our-list.html"),
)


def load_page_copy():
    path = ROOT / "scripts" / "data" / "page-copy.json"
    return json.loads(path.read_text(encoding="utf-8"))


def format_template(path, replacements):
    template = path.read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda match: replacements[match[1]], template)


def current_attribute(key, page):
    return ' aria-current="page"' if key == page else ""


def page_html(album, page, content, *, copy, scripts="", heading=None, subtitle=None):
    current = copy[page]
    heading = heading or current["title"]
    subtitle = subtitle if subtitle is not None else current["subtitle"]
    title = f'{heading} · {album}' if album else heading
    brand = f"{escape(album)}’s <em>Story</em>" if album else escape(copy["memories"]["title"])
    nav = "".join(
        f'<a href="{url}" data-nav="{key}"{current_attribute(key, page)}>'
        f'<span class="nav-mark" aria-hidden="true"></span><span>{escape(copy[key]["title"])}</span></a>'
        for key, url in PAGES
    )
    return format_template(ROOT / "scripts" / "site.html", {
        "title": escape(title), "heading": escape(heading), "subtitle": escape(subtitle),
        "brand": brand,
        "nav": nav, "page": page, "content": content, "scripts": scripts,
    })


def markdown_list():
    parser = MarkdownIt("commonmark", {"html": False})
    content = ROOT / "content" / "our-list.md"
    if not content.is_file():
        content = content.with_name("our-list.example.md")
    source = content.read_text(encoding="utf-8")
    environment = {}
    tokens = parser.parse(source, environment)
    sections = [("list-intro", [])]
    for token in tokens:
        if token.type == "heading_open" and token.tag == "h2" and token.level == 0:
            sections.append(("list-section", []))
        sections[-1][1].append(token)
    return '<div class="list-page">' + "".join(
        f'<div class="{style}">{parser.renderer.render(group, parser.options, environment)}</div>'
        for style, group in sections if group
    ) + '</div>'


def world_thumbnail(entry, stage):
    key = hashlib.sha256((entry["asset_id"] + ":world-thumbnail").encode()).hexdigest()
    filename = f"media-{key}-{media_version(entry)}.jpg"
    previous = SITE / filename
    if previous.is_file():
        os.link(previous, stage / filename)
    else:
        with Image.open(cache_path(entry, entry["media"])) as original:
            image = ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), (144, 144), Image.Resampling.LANCZOS)
            image.save(stage / filename, quality=79, optimize=True)
    return "/" + filename


def perspective_gallery(group):
    columns = []
    for role, heading in (("partner", "Through her eyes"), ("self", "Through my eyes")):
        photos = []
        for item in group:
            if role not in item["choices"]:
                continue
            src = "/" + media_stem(item["entry"]) + ".jpg"
            comments = "".join(f"<blockquote>{escape(text)}</blockquote>" for text in item["choices"][role])
            photos.append(
                f'<figure class="perspective-photo"><img src="{src}" alt="Photo selected for this perspective" loading="lazy">'
                f'<figcaption>{comments}<a href="{escape(item["memory"])}">View in Our Memories</a></figcaption></figure>'
            )
        columns.append(
            f'<section class="perspective"><h2>{heading}</h2>{"".join(photos)}</section>'
        )
    return (
        '<a class="back-memory" href="/our-world.html">← Back to the globe</a>'
        f'<div class="perspectives">{"".join(columns)}</div>'
    )


def world_page(entries, stage, *, album=None, copy=None):
    candidates = []
    for offset, entry in enumerate(entries):
        if entry["kind"] != "photo" or not entry["media"]:
            continue
        choices = selections(entry)
        day = capture_day(entry, TZ)
        if not choices or not day:
            continue
        point = photo_coordinates(cache_path(entry, entry["media"]))
        if point is None:
            continue
        memory = memory_page_path(offset // MEMORIES_PER_PAGE + 1) + "#memory-" + entry["asset_id"]
        candidates.append({"entry": entry, "point": point, "day": day, "choices": choices, "memory": memory})

    markers = []
    for group in reversed(matched_groups(candidates)):
        cover = group[0]
        entry = cover["entry"]
        day = cover["day"]
        label = f'{day:%B} {day.day}, {day.year}'
        lat, lon = (round(value, 2) for value in cover["point"])
        coordinate = f'{abs(lat):.2f}° {"N" if lat >= 0 else "S"} · {abs(lon):.2f}° {"E" if lon >= 0 else "W"}'
        key = hashlib.sha256(f'{day}:{entry["asset_id"]}'.encode()).hexdigest()[:24]
        filename = f"world-{key}.html"
        (stage / filename).write_text(
            page_html(album, "world", perspective_gallery(group), copy=copy or load_page_copy(),
                      heading=label, subtitle=coordinate), encoding="utf-8",
        )
        markers.append({
            "id": key, "lat": lat, "lon": lon, "label": label, "coordinate": coordinate,
            "href": "/" + filename, "thumbnail": world_thumbnail(entry, stage),
        })
    (stage / "world-data.json").write_text(json.dumps(markers, separators=(",", ":")), encoding="utf-8")
    if markers:
        summary = f'{len(markers)} shared {"selection" if len(markers) == 1 else "selections"}.'
    else:
        summary = "When you both leave an emoji on photos taken near each other on the same day, your choices will appear here."
    return format_template(ROOT / "scripts" / "world.html", {"summary": summary}), len(markers)


def memory_page_path(number):
    return "/" if number == 1 else f"/memories-{number}.html"


def build_memory_pages(entries, stage, album, copy):
    memory_scripts = (
        '<script defer src="/live.js"></script>'
        '<script defer src="/timeline.js"></script>'
    )
    revision = hashlib.sha256("\n".join(entry["asset_id"] for entry in entries).encode()).hexdigest()
    page_locations = {}
    for offset in range(0, max(len(entries), 1), MEMORIES_PER_PAGE):
        number = offset // MEMORIES_PER_PAGE + 1
        path = memory_page_path(number)
        batch = entries[offset:offset + MEMORIES_PER_PAGE]
        page_locations.update((f'memory-{entry["asset_id"]}', path) for entry in batch)
        timeline = "".join(render_entry(entry, stage) for entry in batch)
        if not timeline:
            timeline = '<p class="empty">第一条有留言或表情的回忆，会出现在这里。</p>'
        controls = []
        if number > 1:
            controls.append(f'<a href="{memory_page_path(number - 1)}" rel="prev">上一批回忆</a>')
        if offset + MEMORIES_PER_PAGE < len(entries):
            controls.append(f'<a href="{memory_page_path(number + 1)}" rel="next">加载更多回忆</a>')
        navigation = (
            '<nav class="timeline-pagination" aria-label="回忆分页">'
            f'{"".join(controls)}<span class="timeline-status" role="status"></span></nav>'
        )
        content = (
            f'<section class="timeline" aria-label="共同记忆时间线" data-revision="{revision}">'
            f'{timeline}</section>{navigation}'
        )
        filename = path.lstrip("/") or "index.html"
        (stage / filename).write_text(
            page_html(album, "memories", content, copy=copy, scripts=memory_scripts), encoding="utf-8",
        )
    (stage / "memory-pages.json").write_text(json.dumps(page_locations, separators=(",", ":")), encoding="utf-8")


def build():
    copy = load_page_copy()
    entries = list(read_sidecars())
    albums = {entry["album"] for entry in entries}
    if len(albums) > 1:
        raise ValueError("Expected files from one iCloud album")
    album = next(iter(albums), None)
    entries.sort(key=lambda item: (item["date"] or "", item["asset_id"]), reverse=True)
    with tempfile.TemporaryDirectory(dir=TMP) as directory:
        work = Path(directory)
        stage = work / "site"
        stage.mkdir(mode=0o700)
        build_memory_pages(entries, stage, album, copy)
        world, count = world_page(entries, stage, album=album, copy=copy)
        pages = {
            "our-list.html": page_html(album, "list", markdown_list(), copy=copy),
            "our-world.html": page_html(album, "world", world, copy=copy, scripts='<script defer src="/d3-geo.min.js"></script><script defer src="/globe.js"></script>'),
        }
        for name, output in pages.items():
            (stage / name).write_text(output, encoding="utf-8")
        for name in (
            "live.js", "timeline.js", "globe.js", "site.css", "data/d3-geo.min.js", "data/land.geojson",
            "data/d3-LICENSE.txt", "data/favicon.png",
        ):
            source = ROOT / "scripts" / name
            shutil.copyfile(source, stage / source.name)
        # Give the configured deployment group access to generated web assets only.
        if TMP.stat().st_mode & stat.S_ISGID:
            for asset in stage.iterdir():
                asset.chmod(0o640)
            stage.chmod(0o2750)
        publish(stage, work / "previous-site")
    print(f"Built three static pages with {len(entries)} memories and {count} shared selections.")


def main():
    os.umask(0o077)
    TMP.mkdir(exist_ok=True, mode=0o700)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    with (TMP / "archive.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        build()


if __name__ == "__main__":
    main()
