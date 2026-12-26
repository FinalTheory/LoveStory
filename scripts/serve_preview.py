"""Serve only generated timeline assets. Use an SSH tunnel to access the preview."""
import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import shutil
from urllib.parse import urlsplit

MEDIA = re.compile(r"media-[a-f0-9]{64}-[a-f0-9]{16}\.(jpg|mp4|mov)")
MEDIA_TYPES = {"jpg": "image/jpeg", "mp4": "video/mp4", "mov": "video/quicktime"}
PAGE_ASSETS = {
    "our-list.html": "text/html; charset=utf-8", "our-world.html": "text/html; charset=utf-8",
    "site.css": "text/css; charset=utf-8", "globe.js": "text/javascript; charset=utf-8",
    "d3-geo.min.js": "text/javascript; charset=utf-8", "d3-LICENSE.txt": "text/plain; charset=utf-8",
    "land.geojson": "application/geo+json", "world-data.json": "application/json",
}


ROOT = Path(__file__).resolve().parents[1]
ASSETS = {"": ("index.html", "text/html; charset=utf-8"),
          "live.js": ("live.js", "text/javascript; charset=utf-8")}


class PreviewHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.respond(send_body=False)

    def do_GET(self):
        self.respond(send_body=True)

    def respond(self, send_body):
        parts = urlsplit(self.path).path.split("/")
        if len(parts) != 3 or not secrets.compare_digest(parts[1].encode(), self.server.token.encode()):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        asset = ASSETS.get(parts[2])
        if re.fullmatch(r"world-[a-f0-9]{24}\.html", parts[2]):
            asset = (parts[2], "text/html; charset=utf-8")
        if parts[2] in PAGE_ASSETS:
            asset = (parts[2], PAGE_ASSETS[parts[2]])
        name = MEDIA.fullmatch(parts[2])
        if name:
            asset = (name[0], MEDIA_TYPES[name[1]])
        if not asset:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        name, content_type = asset
        try:
            stream = (ROOT / "html" / name).open("rb")
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        with stream:
            stream.seek(0, 2)
            size = stream.tell()
            start, end = 0, size - 1
            range_header = self.headers.get("Range")
            if range_header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                if match:
                    first, last = match.groups()
                    if first:
                        start, end = int(first), min(int(last), end) if last else end
                    elif last:
                        start = max(0, size - int(last))
                if not match or not any(match.groups()) or not 0 <= start <= end < size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(HTTPStatus.PARTIAL_CONTENT if range_header else HTTPStatus.OK)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' https://cdn.apple-livephotoskit.com; connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; worker-src blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.send_header("Accept-Ranges", "bytes")
            if range_header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if send_body:
                stream.seek(start)
                try:
                    if not range_header:
                        shutil.copyfileobj(stream, self.wfile)
                    else:
                        remaining = end - start + 1
                        while remaining > 0:
                            chunk = stream.read(min(remaining, 64 * 1024))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8793)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()
    token_file = ROOT / "tmp" / "preview-token"
    token = token_file.read_text().strip()
    if len(token) < 32 or not token.isascii():
        raise ValueError("Expected a random ASCII token in tmp/preview-token")
    with ThreadingHTTPServer((args.bind, args.port), PreviewHandler) as server:
        server.token = token
        print(f"Private preview listening on port {args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
