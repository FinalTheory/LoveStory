"""Incrementally mirror one private iCloud shared album into images/."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request

from icloudpd_session import COOKIE_DIRECTORY, ROOT, CloudKitError, field, open_session, request_json, shared_collection

IMAGES = ROOT / "images"
TMP = ROOT / "tmp"
STATE_DIR = ROOT / "state"
STATE = STATE_DIR / "shared-collection.json"
POSTS = STATE_DIR / "post-interactions.json"
UNSELECTED = STATE_DIR / "unselected-media"
ORIGINALS = STATE_DIR / "previous-originals"
POLICY_VERSION = 6
RENDITION_RECHECK_SECONDS = 300
EXPIRED_CURSOR = {"CHANGE_TOKEN_EXPIRED", "SYNC_TOKEN_EXPIRED", "TOKEN_EXPIRED"}
PHOTO_RENDITIONS = ("resJPEGMed", "resOriginal")
VIDEO_RENDITIONS = ("resVidMed", "resVidSmall")
LEGACY_STATE = IMAGES / ".shared-collection-state.json"
FIELDS = {
    "CPLAsset": ("masterRef", "assetDate", "assetBatchId", "timeZoneOffset", "isDeleted", "isExpunged"),
    "CPLMaster": ("dataClassType", "originalCreationDate", "resOriginalVidComplRes") + tuple(
        prefix + suffix for prefix in PHOTO_RENDITIONS + VIDEO_RENDITIONS
        for suffix in ("Res", "FileSize", "FileType", "Width", "Height")
    ),
    "CPLTextComment": ("associatedAssetRef", "postRef", "commentText", "commentTimestamp", "recordModificationDate"),
    "CPLPost": ("caption", "postTimestamp"),
    "CPLReact": ("associatedAssetRef", "postRef", "emojiStringEnc", "commentTimestamp"),
}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def save(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=TMP, delete=False) as file:
        temporary = Path(file.name)
        file.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def projected(record):
    kind = record["recordType"]
    values = {}
    for name in FIELDS[kind]:
        value = field(record, name)
        if name.endswith("Res") and isinstance(value, dict):
            value = {key: value[key] for key in ("fileChecksum", "referenceChecksum") if key in value}
        if value is not None:
            values[name] = {"value": value}
    created = record.get("created", {})
    return {
        "recordName": record["recordName"], "recordType": kind,
        "recordChangeTag": record.get("recordChangeTag"), "fields": values,
        "created": {k: created[k] for k in ("userRecordName", "timestamp") if k in created},
        "modified_at": record.get("modified", {}).get("timestamp"),
    }


def read_delta(opener, base, query, zone, previous):
    records = dict(previous.get("records", {}))
    fresh_masters = {}
    token = previous.get("token")
    pages = changes = 0
    while True:
        options = {"zoneID": zone, "resultsLimit": 100}
        if token:
            options["syncToken"] = token
        page = request_json(opener, base + "changes/zone", {"zones": [options]}, "zone changes", query)["zones"][0]
        pages += 1
        if page.get("serverErrorCode"):
            raise CloudKitError("zone changes", 200, page["serverErrorCode"])
        for record in page["records"]:
            name = record["recordName"]
            if record.get("deleted"):
                changes += records.pop(name, None) is not None
            elif record.get("recordType") in FIELDS:
                new = projected(record)
                changes += records.get(name) != new
                records[name] = new
                if new["recordType"] == "CPLMaster":
                    fresh_masters[name] = record
        next_token = page.get("syncToken") or token
        if not page["moreComing"]:
            if not next_token:
                raise RuntimeError("iCloud did not return a usable collection cursor")
            return records, fresh_masters, next_token, pages, changes
        if not next_token or next_token == token:
            raise RuntimeError("iCloud pagination cursor did not advance")
        token = next_token


def resolve_authors(account, share):
    ds_info = account["dsInfo"]
    login_ids = {str(ds_info.get(key) or "").casefold() for key in ("appleId", "primaryEmail", "iCloudAppleIdAlias")}
    login_ids.discard("")
    people = {}
    own_ids = set()
    accepted_ids = set()
    for participant in share.get("participants", []):
        identity = participant.get("userIdentity", {})
        key = identity.get("userRecordName")
        if not key:
            continue
        name = identity.get("nameComponents", {})
        email = str(identity.get("lookupInfo", {}).get("emailAddress") or "").casefold()
        if email in login_ids:
            own_ids.add(key)
        if participant.get("acceptanceStatus") == "ACCEPTED":
            accepted_ids.add(key)
        people[key] = {
            "name": " ".join(name[k] for k in ("givenName", "familyName") if name.get(k)) or "相册成员",
            "style": "self" if key in own_ids else "unknown",
        }
    peer_ids = accepted_ids - own_ids
    if len(own_ids & accepted_ids) == 1 and len(peer_ids) == 1:
        people[next(iter(peer_ids))]["style"] = "partner"
    return people


def timestamp(milliseconds):
    return dt.datetime.fromtimestamp(milliseconds / 1000, tz=dt.UTC).isoformat() if milliseconds else None


def references(record, kind):
    return (field(record, kind) or {}).get("recordName")


def interactions(records, authors):
    attached = {"asset": {}, "post": {}}
    for record in records.values():
        kind = record["recordType"]
        if kind not in {"CPLTextComment", "CPLReact"}:
            continue
        if kind == "CPLTextComment" and not field(record, "commentText"):
            continue
        ref = references(record, "associatedAssetRef")
        scope = "asset" if ref else "post"
        ref = ref or references(record, "postRef")
        if not ref:
            continue
        created = record["created"]
        author_id = created.get("userRecordName")
        author = authors.get(author_id, {"name": "相册成员", "style": "unknown"})
        item = {
            "id": record["recordName"], "author_id": author_id, "author": author["name"],
            "author_style": author["style"], "scope": scope,
            "date": timestamp(field(record, "commentTimestamp") or created.get("timestamp")),
        }
        if kind == "CPLTextComment":
            modified = record.get("modified_at") or field(record, "recordModificationDate")
            # Creation and modification timestamps use CloudKit milliseconds.
            item.update(kind="comment", text=field(record, "commentText"), updated_at=timestamp(modified))
        else:
            item.update(kind="reaction", emoji_encoded=field(record, "emojiStringEnc"))
        attached[scope].setdefault(ref, []).append(item)
    return attached


def media_signature(master, prefix):
    resource = field(master, prefix + "Res") or {}
    return {
        "checksum": resource.get("fileChecksum") or resource.get("referenceChecksum"),
        "bytes": field(master, prefix + "FileSize"),
    }


FILE_TYPES = {
    "public.jpeg": ".jpg", "public.png": ".png", "public.heic": ".heic",
    "public.heif": ".heif", "com.apple.quicktime-movie": ".mov", "public.mpeg-4": ".mp4",
}


def download_file(master, prefix, staging, expected):
    resource = field(master, prefix + "Res")
    url = resource["downloadURL"]
    origin = urllib.parse.urlsplit(url)
    if origin.scheme != "https" or not (origin.hostname or "").endswith(".icloud-content.com"):
        raise RuntimeError("Unexpected iCloud media origin")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as response, staging.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    if output.tell() > expected:
                        raise RuntimeError(f"{prefix}: excessive download size")
            if staging.stat().st_size == expected:
                return
            if attempt == 2:
                raise RuntimeError(f"Incomplete {prefix} download")
        except urllib.error.HTTPError as error:
            if attempt == 2 or error.code not in {429, 500, 502, 503, 504}:
                raise RuntimeError(f"{prefix} download: HTTP {error.code}") from None
        except OSError:
            if attempt == 2:
                raise RuntimeError(f"{prefix} download: network or file error") from None
        time.sleep(2 ** attempt)


def file_ok(path, count):
    return isinstance(count, int) and count > 0 and path.is_file() and path.stat().st_size == count


def rendition(master, choices):
    return next((name for name in choices if field(master, name + "Res")
                 and isinstance(field(master, name + "FileSize"), int)
                 and field(master, name + "FileSize") > 0), None)


def backup_originals(row, sidecar):
    if not sidecar.is_file():
        return ()
    old = json.loads(sidecar.read_bytes())
    if old.get("awaiting_preferred_rendition"):
        return ()
    paths = []
    for key, role in (("resOriginal", "media"), ("resOriginalVidCompl", "motion")):
        signature = old.get("media_signatures", {}).get(key)
        name = old.get(role)
        if not signature or not name or Path(name).name != name or Path(name).stem != row["asset_id"]:
            continue
        source = IMAGES / name
        if not file_ok(source, signature["bytes"]):
            continue
        ORIGINALS.mkdir(mode=0o700, exist_ok=True)
        dest = ORIGINALS / name
        if dest.exists() and not dest.samefile(source):
            continue
        if not dest.exists():
            os.link(source, dest)
        paths.append((source, dest))
    if paths:
        save(ORIGINALS / sidecar.name, sidecar.read_bytes())
    return paths


def write_bundle(row, needed, full_master):
    sidecar = IMAGES / (row["asset_id"] + ".json")
    downloaded = 0
    old = json.loads(sidecar.read_bytes()) if sidecar.is_file() else {}
    old_name = old.get("media")
    discard_old_fallback = (
        old.get("awaiting_preferred_rendition")
        and old.get("renditions", {}).get("media") == "resOriginal"
        and row.get("renditions", {}).get("media") == PHOTO_RENDITIONS[0]
        and old_name and Path(old_name).name == old_name and Path(old_name).stem == row["asset_id"]
        and old_name not in (row["media"], row["motion"])
    )
    with tempfile.TemporaryDirectory(dir=TMP) as temporary:
        staged = []
        for prefix, name, expected, legacy in needed:
            path = Path(temporary) / name
            if legacy:
                os.link(legacy, path)
            else:
                download_file(full_master, prefix, path, expected)
                downloaded += 1
            staged.append((path, IMAGES / name))
        backups = backup_originals(row, sidecar) if staged else ()
        for source, target in staged:
            source.replace(target)
        current = {row["media"], row["motion"]}
        for source, backup in backups:
            if source.name not in current and source.exists() and source.samefile(backup):
                source.unlink()
        data = json_bytes(row)
        updated = not sidecar.is_file() or sidecar.read_bytes() != data
        save(sidecar, data)
        if discard_old_fallback:
            (IMAGES / old_name).unlink(missing_ok=True)
    return downloaded, updated


def materialize(opener, base, query, zone, album, records, masters, authors):
    related = interactions(records, authors)
    jobs = []
    active = set()
    selected = set()
    for asset in records.values():
        if asset["recordType"] != "CPLAsset":
            continue
        # Shared albums can retain removed assets and their comments in zone changes.
        if field(asset, "isDeleted") == 1 or field(asset, "isExpunged") == 1:
            continue
        key = asset["recordName"]
        # This album uses UUID record names. Keep the server's exact spelling.
        if str(uuid.UUID(key)).lower() != key.lower():
            raise RuntimeError("Unexpected iCloud asset identifier format")
        active.add(key)
        items = sorted(related["asset"].get(key, []), key=lambda item: (item["date"] or "", item["id"]))
        if not items:
            continue
        selected.add(key)
        master_id = references(asset, "masterRef")
        master = records.get(master_id)
        if not master:
            raise RuntimeError(f"No catalogued media for {key}")
        is_video = field(master, "dataClassType") == 2
        primary = rendition(master, VIDEO_RENDITIONS if is_video else PHOTO_RENDITIONS)
        live = None
        still_or_video = companion = None
        paths = []
        if primary:
            media_type = field(master, primary + "FileType")
            extension = FILE_TYPES.get(media_type, ".mp4" if is_video else ".jpg")
            still_or_video = key + extension
            paths.append((primary, still_or_video))
            if not is_video and field(master, "resOriginalVidComplRes"):
                live = rendition(master, VIDEO_RENDITIONS)
                if live:
                    companion = key + ".mov"
                    paths.append((live, companion))
        signatures = {prefix: media_signature(master, prefix) for prefix, _ in paths}
        sidecar = IMAGES / (key + ".json")
        parked_sidecar = UNSELECTED / sidecar.name
        cached_sidecar = sidecar if sidecar.is_file() else parked_sidecar
        previous = json.loads(cached_sidecar.read_bytes()) if cached_sidecar.is_file() else {}
        needed = []
        for prefix, name in paths:
            signature = signatures[prefix]
            if previous.get("media_signatures", {}).get(prefix) == signature and file_ok(IMAGES / name, signature["bytes"]):
                continue
            parked_path = UNSELECTED / name
            if previous.get("media_signatures", {}).get(prefix) == signature and file_ok(parked_path, signature["bytes"]):
                cached = parked_path
            else:
                cached = None
            needed.append((prefix, name, signature["bytes"], cached))
        if any(legacy is None for _, _, _, legacy in needed):
            if master_id not in masters:
                response = request_json(opener, base + "records/lookup", {
                    "zoneID": zone, "records": [{"recordName": master_id}],
                }, "browser media lookup", query)
                masters[master_id] = response["records"][0]
            if any(media_signature(masters[master_id], prefix) != signatures[prefix] for prefix, _ in paths):
                raise RuntimeError("iCloud media changed during sync; rerun for the new revision")
        post_id = field(asset, "assetBatchId")
        row = {
            "schema": 2, "album": album, "asset_id": key,
            "date": timestamp(field(asset, "assetDate") or field(master, "originalCreationDate")),
            "capture_offset_seconds": field(asset, "timeZoneOffset"),
            "kind": "video" if is_video else "photo",
            "source_status": "active", "media": still_or_video, "motion": companion,
            "media_signatures": signatures, "post_id": post_id,
            "renditions": {"media": primary, "motion": live},
            "awaiting_preferred_rendition": not is_video and primary != PHOTO_RENDITIONS[0],
            "comments": [item for item in items if item["kind"] == "comment"],
            "reactions": [item for item in items if item["kind"] == "reaction"],
        }
        jobs.append((row, needed, masters.get(master_id)))
    downloads = updated = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        for done, (received, changed) in enumerate(pool.map(lambda job: write_bundle(*job), jobs), 1):
            downloads += received
            updated += changed
            if done % 25 == 0 and downloads:
                print(f"Processed {done}/{len(jobs)} media groups; {downloads} files downloaded.", flush=True)
    parked = park_unselected(active, selected)
    posts = {
        record["recordName"]: {
            "caption": field(record, "caption"),
            "interactions": sorted(related["post"].get(record["recordName"], []),
                                   key=lambda item: (item["date"] or "", item["id"])),
        }
        for record in records.values() if record["recordType"] == "CPLPost"
    }
    save(POSTS, json_bytes(posts))
    return len(jobs), downloads, updated, parked


def park_unselected(active, selected):
    parked = 0
    for path in IMAGES.glob("*.json"):
        if path.stem in selected:
            continue
        row = json.loads(path.read_bytes())
        if row.get("schema") != 2 or row.get("asset_id") != path.stem:
            continue
        UNSELECTED.mkdir(mode=0o700, exist_ok=True)
        # A per-item version folder is needed only if both cached copies differ.
        target = UNSELECTED
        names = [name for name in (row["media"], row["motion"]) if name]
        for name in names:
            file = Path(name)
            if file.name != name or file.stem != path.stem:
                raise ValueError(f"Invalid cached media path for {path.stem}")
        if any((target / name).exists() and (IMAGES / name).exists()
               and not (target / name).samefile(IMAGES / name) for name in names):
            # Preserve the previous parked revision and make the newest copy reusable.
            archive = Path(tempfile.mkdtemp(prefix=path.stem + "-", dir=UNSELECTED))
            for name in [path.name, *names]:
                if (UNSELECTED / name).exists():
                    (UNSELECTED / name).replace(archive / name)
        for name in names:
            media = IMAGES / name
            target = UNSELECTED / name
            if media.exists():
                if target.exists() and media.samefile(target):
                    media.unlink()
                else:
                    media.replace(target)
            elif not target.exists():
                raise FileNotFoundError(f"Missing cached media {name}")
        row["source_status"] = "unselected" if path.stem in active else "removed"
        row.pop("caption", None)
        for kind in ("comments", "reactions"):
            row[kind] = [item for item in row[kind] if item.get("scope") == "asset"]
        save(UNSELECTED / path.name, json_bytes(row))
        path.unlink()
        parked += 1
    return parked


def refresh_pending_renditions(opener, base, query, zone, records, masters, last_checked, now):
    if now - last_checked < RENDITION_RECHECK_SECONDS:
        return last_checked
    pending = set()
    for path in IMAGES.glob("*.json"):
        row = json.loads(path.read_bytes())
        if row.get("awaiting_preferred_rendition"):
            asset = records.get(row["asset_id"])
            master = references(asset, "masterRef") if asset else None
            if master and master not in masters:
                pending.add(master)
    names = sorted(pending)
    for start in range(0, len(names), 25):
        batch = names[start:start + 25]
        try:
            result = request_json(opener, base + "records/lookup", {
                "zoneID": zone, "records": [{"recordName": name} for name in batch],
            }, "preferred rendition lookup", query)
        except RuntimeError as error:
            print(f"Deferred preferred rendition check: {error}", flush=True)
            return last_checked
        for record in result["records"]:
            if record.get("recordType") == "CPLMaster" and record["recordName"] in batch:
                name = record["recordName"]
                records[name] = projected(record)
                masters[name] = record
    return now


def sync(album, full_rescan=False, cookie_directory=COOKIE_DIRECTORY, username=None):
    opener = open_session(cookie_directory, username)
    account = request_json(opener, "https://setup.icloud.com/setup/ws/1/validate", {}, "session validation")
    base, query, zone, share = shared_collection(opener, account, album)
    source = STATE if STATE.is_file() else LEGACY_STATE
    previous = json.loads(source.read_bytes()) if source.is_file() else {}
    if previous and previous.get("zone") != zone:
        raise RuntimeError("This archive is bound to a different iCloud album")
    if full_rescan or previous.get("schema") != POLICY_VERSION:
        previous = {}
    try:
        records, masters, token, pages, changes = read_delta(opener, base, query, zone, previous)
    except CloudKitError as error:
        if not previous or error.code not in EXPIRED_CURSOR:
            raise
        previous = {}
        print("iCloud cursor expired; rebuilding the metadata index with cached media.", flush=True)
        records, masters, token, pages, changes = read_delta(opener, base, query, zone, previous)
    print(f"{'Incremental' if previous else 'Full'} listing: {pages} page(s), {changes} changed records.", flush=True)
    checked = refresh_pending_renditions(opener, base, query, zone, records, masters,
                                         previous.get("renditions_checked_at", 0), int(time.time()))
    authors = resolve_authors(account, share)
    count, downloads, sidecars, parked = materialize(opener, base, query, zone, album, records, masters, authors)
    save(STATE, json_bytes({"schema": POLICY_VERSION, "zone": zone, "token": token, "records": records,
                           "renditions_checked_at": checked}))
    print(f"Selected {count} media groups; {downloads} media downloads; {sidecars} changed sidecars; "
          f"{parked} groups moved out of the active cache.", flush=True)


def add_sync_options(parser):
    parser.add_argument("--album", help="shared album name (defaults to .lovestory.json)")
    parser.add_argument("--daemon", action="store_true", help="keep syncing and publishing every 30 seconds")
    parser.add_argument("--full-rescan", action="store_true", help="read the entire album again, reusing cached media")
    parser.add_argument("--cookie-directory", type=Path, default=COOKIE_DIRECTORY)
    parser.add_argument("--username", help="select the session file for this Apple Account")


def run_sync(options):
    os.umask(0o077)
    if not options.album:
        config = ROOT / ".lovestory.json"
        if config.is_file():
            options.album = json.loads(config.read_text(encoding="utf-8")).get("album")
    if not isinstance(options.album, str) or not options.album.strip():
        raise SystemExit("Set an album in .lovestory.json or pass --album.")
    for directory in (IMAGES, STATE_DIR, TMP):
        directory.mkdir(exist_ok=True, mode=0o700)
    if options.daemon:
        from sync_daemon import run_daemon
        run_daemon(options)
        return
    with (TMP / "archive.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sync(options.album, options.full_rescan, options.cookie_directory, options.username)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_sync_options(parser)
    run_sync(parser.parse_args())


if __name__ == "__main__":
    main()
