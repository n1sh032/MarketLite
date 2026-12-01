"""Open a one-use local operator link in the default browser."""
import argparse
from contextlib import closing
from hashlib import sha256
import secrets
import os
import webbrowser

from .config import load_settings
from .storage import Store


def issue(store):
    token = secrets.token_urlsafe(32)
    store.set_pairing_digest(sha256(token.encode()).hexdigest())
    return token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid local port")
    with closing(Store(load_settings().database)) as store:
        token = issue(store)
    for name in ("ALPACA_PAPER_API_KEY", "ALPACA_PAPER_API_SECRET"):
        os.environ.pop(name, None)
    if not webbrowser.open(f"http://127.0.0.1:{args.port}/#pair={token}"):
        parser.exit(1, "Could not open the default browser.\n")


if __name__ == "__main__":
    main()
