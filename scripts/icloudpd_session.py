"""Support the session files produced by the upstream icloudpd CLI."""
import http.cookiejar
import json
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
COOKIE_DIRECTORY = ROOT / "session"


def open_session(directory=COOKIE_DIRECTORY, username=None):
    if username:
        stem = re.sub(r"[^A-Za-z0-9_]", "", username.lower())
        paths = [Path(directory) / stem]
    else:
        paths = [path for path in Path(directory).iterdir() if path.is_file() and not path.name.endswith(".session")]
    jars = []
    for path in paths:
        if path.is_file():
            jar = http.cookiejar.LWPCookieJar(str(path))
            try:
                jar.load(ignore_discard=True)
            except http.cookiejar.LoadError:
                continue
            jars.append(jar)
    if len(jars) != 1:
        raise RuntimeError("Expected one icloudpd session cookie jar; specify the Apple Account if needed")
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jars[0]))


class CloudKitError(RuntimeError):
    def __init__(self, operation, status, code=None):
        self.code = code
        label = f" ({code})" if code else ""
        super().__init__(f"{operation}: HTTP {status}{label}")


def request_json(opener, url, payload, operation, query=None):
    if query:
        url += "?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, json.dumps(payload).encode(), headers={
        "Content-Type": "text/plain;charset=UTF-8", "Origin": "https://www.icloud.com",
        "Referer": "https://www.icloud.com/",
    })
    try:
        with opener.open(request, timeout=125) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        try:
            code = json.loads(error.read(16384)).get("serverErrorCode")
        except (OSError, TypeError, ValueError, AttributeError):
            code = None
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z_]{1,64}", code):
            code = None
        raise CloudKitError(operation, error.code, code) from None
    except (OSError, ValueError):
        raise RuntimeError(f"{operation}: transport or JSON failure") from None
    return result


def field(record, name):
    return record.get("fields", {}).get(name, {}).get("value")


def shared_collection(opener, account, album_name):
    service = account["webservices"]["ckdatabasews"]["url"].rstrip("/")
    database = service + "/database/1/com.apple.photos.cloud/production"
    query = {
        "dsid": account["dsInfo"]["dsid"],
        "remapEnums": "true",
        "getCurrentSyncToken": "true",
        "clientBuildNumber": "2646Build24",
    }
    matches = []
    for scope in ("private", "shared"):
        base = f"{database}/{scope}/"
        url = base + "zones/list?" + urllib.parse.urlencode(query)
        with opener.open(urllib.request.Request(url, headers={"Origin": "https://www.icloud.com"}), timeout=20) as response:
            zones = json.load(response)["zones"]
        for entry in zones:
            zone = entry["zoneID"]
            if entry.get("deleted") or not zone["zoneName"].startswith("SharedCollection"):
                continue
            response = request_json(opener, base + "records/lookup", {
                "zoneID": zone,
                "records": [{"recordName": "cloudkit.zoneshare"}],
            }, "share lookup", query)
            matches.extend((base, query, zone, share) for share in response["records"]
                           if field(share, "cloudkit.title") == album_name)
    if len(matches) != 1:
        raise RuntimeError(f"Expected one matching Shared Collection, found {len(matches)}")
    return matches[0]
