"""Run the shared-album sync and publish changed site inputs."""
import fcntl
import hashlib
import logging
import signal
from threading import Event

from build_timeline import SITE, build
from sync_timeline import IMAGES, ROOT, STATE_DIR, TMP, save, sync

INTERVAL_SECONDS = 30
PUBLISHED = STATE_DIR / "published-input.sha256"
REQUIRED_PAGES = ("index.html", "our-list.html", "our-world.html", "world-data.json", "memory-pages.json", "timeline.js")


def input_digest():
    digest = hashlib.sha256()
    paths = {*IMAGES.glob("*.json"), *(ROOT / "content").glob("*.md")}
    scripts = ROOT / "scripts"
    for suffix in ("py", "js", "html", "css"):
        paths.update(scripts.glob(f"*.{suffix}"))
    paths.update((scripts / "data").glob("*"))
    for path in sorted(paths):
        if path.is_file():
            digest.update(str(path.relative_to(ROOT)).encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return (digest.hexdigest() + "\n").encode()


def publish_if_changed():
    current = input_digest()
    if (PUBLISHED.is_file() and PUBLISHED.read_bytes() == current
            and all((SITE / filename).is_file() for filename in REQUIRED_PAGES)):
        print("Site inputs unchanged; skipping build.", flush=True)
        return
    build()
    save(PUBLISHED, current)
    print("Published updated static site.", flush=True)


def daemon_loop(options, stop):
    full_rescan = options.full_rescan
    while not stop.is_set():
        try:
            with (TMP / "archive.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if stop.is_set():
                    break
                sync(options.album, full_rescan, options.cookie_directory, options.username)
                full_rescan = False
                publish_if_changed()
        except Exception:
            logging.exception("Sync or publish failed; retrying in %s seconds", INTERVAL_SECONDS)
        stop.wait(INTERVAL_SECONDS)


def run_daemon(options):
    stop = Event()

    def stop_after_current_operation(_signum, _frame):
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop_after_current_operation)
    print(f"Starting automatic sync; {INTERVAL_SECONDS}s between rounds.", flush=True)
    daemon_loop(options, stop)
