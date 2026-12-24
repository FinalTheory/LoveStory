import argparse
import collections
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from icloudpd_session import ROOT, field, open_session, request_json, shared_collection


def secure_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def scan_collection(opener, base, query, zone):
    records = {}
    request = {"zoneID": zone, "resultsLimit": 100}
    while True:
        result = request_json(opener, base + "changes/zone", {"zones": [request]}, "zone scan", query)["zones"][0]
        for record in result["records"]:
            if record.get("deleted"):
                records.pop(record["recordName"], None)
            else:
                records[record["recordName"]] = record
        if not result["moreComing"]:
            return records
        token = result.get("syncToken")
        if not token or request.get("syncToken") == token:
            raise RuntimeError("Zone pagination did not advance")
        request["syncToken"] = token


def comment_query(opener, base, query, zone, index, field_name, record):
    result = request_json(opener, base + "records/query", {
        "zoneID": zone,
        "query": {
            "recordType": index,
            "filterBy": [{
                "fieldName": field_name,
                "comparator": "EQUALS",
                "fieldValue": {"type": "REFERENCE", "value": {"recordName": record["recordName"], "action": "NONE"}},
            }],
        },
        "resultsLimit": 20,
    }, index, query)
    return len(result["records"])


def download_photo(records):
    for asset in records.values():
        if asset.get("recordType") != "CPLAsset":
            continue
        reference = field(asset, "masterRef") or {}
        master = records.get(reference.get("recordName"), {})
        resource = field(master, "resOriginalRes") or {}
        url = resource.get("downloadURL")
        expected = field(master, "resOriginalFileSize")
        if not url or not expected or not 0 < int(expected) <= 32 * 1024 * 1024:
            continue
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".icloud-content.com"):
            continue
        try:
            with urllib.request.urlopen(url, timeout=45) as response:
                data = response.read(int(expected) + 1)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Sample photo download: HTTP {error.code}") from None
        except OSError:
            raise RuntimeError("Sample photo download: transport failure") from None
        if len(data) == int(expected) and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
            destination = ROOT / "images" / "media-sample.jpg"
            temporary = destination.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(destination)
            print(f"Original JPEG sample downloaded: {destination.name}, {len(data):,} bytes", flush=True)
            return
    raise RuntimeError("No complete JPEG sample found")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--album", required=True)
    parser.add_argument("--download-sample", action="store_true")
    args = parser.parse_args()

    opener = open_session()
    account = request_json(opener, "https://setup.icloud.com/setup/ws/1/validate", {}, "session validation")
    base, query, zone, share = shared_collection(opener, account, args.album)
    records = scan_collection(opener, base, query, zone)
    counts = collections.Counter(r["recordType"] for r in records.values())
    print("Reused persistent session. Matched Shared Collection and completed its scan.", flush=True)
    for kind in ("CPLAsset", "CPLPost", "CPLReact", "CPLTextComment"):
        print(f"{kind}: {counts[kind]}", flush=True)

    for kind, index, name in (
        ("CPLAsset", "CPLTextCommentForAsset", "associatedAssetRef"),
        ("CPLPost", "CPLTextCommentForPost", "postRef"),
    ):
        item = next((record for record in records.values() if record["recordType"] == kind), None)
        if item:
            print(f"{index}: {comment_query(opener, base, query, zone, index, name, item)} rows for one sample", flush=True)

    participants = {}
    for participant in share.get("participants", []):
        identity = participant.get("userIdentity", {})
        user_id = identity.get("userRecordName")
        names = identity.get("nameComponents", {})
        if user_id:
            participants[user_id] = " ".join(names[k] for k in ("givenName", "familyName") if names.get(k))
    comments = []
    for record in records.values():
        if record["recordType"] != "CPLTextComment":
            continue
        created = record.get("created", {})
        author_id = created.get("userRecordName")
        timestamp = field(record, "commentTimestamp") or created.get("timestamp")
        comments.append({
            "id": record["recordName"],
            "asset_id": (field(record, "associatedAssetRef") or {}).get("recordName"),
            "post_id": (field(record, "postRef") or {}).get("recordName"),
            "text": field(record, "commentText"),
            "author": participants.get(author_id),
            "author_id": author_id,
            "created_at": dt.datetime.fromtimestamp(timestamp / 1000, tz=dt.UTC).isoformat() if timestamp else None,
        })
    if comments:
        secure_json(ROOT / "images" / "comments-sample.json", {"album": args.album, "comments": comments})
        for key in ("text", "author", "created_at"):
            print(f"Comments with {key}: {sum(bool(c[key]) for c in comments)}/{len(comments)}", flush=True)
    if args.download_sample:
        download_photo(records)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, urllib.error.URLError) as error:
        sys.exit(str(error))
