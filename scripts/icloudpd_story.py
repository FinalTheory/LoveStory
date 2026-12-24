"""Companion command for upstream icloudpd and private Shared Albums."""
import argparse
import os
from pathlib import Path
import subprocess

from icloudpd_session import COOKIE_DIRECTORY, ROOT, open_session, request_json
from sync_timeline import add_sync_options, run_sync


def authenticate(options):
    options.cookie_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    command = [
        str(options.icloudpd_bin), "--username", options.username, "--password-provider", "console",
        "--mfa-provider", "console", "--auth-only", "--cookie-directory", str(options.cookie_directory),
    ]
    if options.adp_web_access:
        command.append("--adp-web-access")
    subprocess.run(command, check=True)


def check(options):
    opener = open_session(options.cookie_directory, options.username)
    account = request_json(opener, "https://setup.icloud.com/setup/ws/1/validate", {}, "session validation")
    if not account.get("dsInfo", {}).get("dsid") or account.get("hsaChallengeRequired"):
        raise SystemExit("The icloudpd session needs authentication.")
    if not account.get("webservices", {}).get("ckdatabasews", {}).get("url"):
        raise SystemExit("The session does not offer the CloudKit web service.")
    print("icloudpd session is valid for the Shared Albums companion.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    auth = commands.add_parser("auth", help="delegate login and 2FA to upstream icloudpd")
    auth.add_argument("--username", required=True)
    auth.add_argument("--cookie-directory", type=Path, default=COOKIE_DIRECTORY)
    auth.add_argument("--icloudpd-bin", type=Path, default=ROOT / "tmp/venv/bin/icloudpd")
    auth.add_argument("--adp-web-access", action="store_true")
    auth.set_defaults(handler=authenticate)
    status = commands.add_parser("check", help="validate the existing cookie jar without refreshing it")
    status.add_argument("--username")
    status.add_argument("--cookie-directory", type=Path, default=COOKIE_DIRECTORY)
    status.set_defaults(handler=check)
    sync = commands.add_parser("sync", help="sync comments and selected Shared Album renditions")
    add_sync_options(sync)
    sync.set_defaults(handler=run_sync)
    options = parser.parse_args()
    options.handler(options)


if __name__ == "__main__":
    main()
