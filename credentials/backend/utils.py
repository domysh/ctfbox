import hmac
import json
import os
import time
from collections import deque
from threading import Lock

from flask import request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEBUG = os.getenv("DEBUG", "0").strip() == "1"

# In the container the game files are mounted next to the code; while developing
# they are the ones of the repository.
DATA_DIR = os.path.join(BASE_DIR, "../..") if DEBUG else BASE_DIR


def load_config_data():
    with open(os.path.join(DATA_DIR, "config.json")) as f:
        return json.load(f)


def wireguard_path(team_id, file_name):
    return os.path.join(DATA_DIR, "router/configs", f"team{team_id}", file_name)


def load_pins():
    """Every pin of the game, as written by the router next to the profiles."""
    pins = []
    for team in load_config_data()["teams"]:
        if team["nop"]:
            continue
        try:
            with open(wireguard_path(team["id"], "pins.json")) as f:
                pins += json.load(f)
        except FileNotFoundError:
            continue  # its profiles are not generated yet
    return pins


def same_secret(given, expected):
    # "replace" because JSON can carry strings that UTF-8 cannot.
    return bool(expected) and hmac.compare_digest(
        str(given).encode(errors="replace"), str(expected).encode()
    )


def json_field(name):
    data = request.get_json(silent=True)
    return data.get(name) if isinstance(data, dict) else None


class FailureLimit:
    """Stops who keeps guessing: a pin is only six digits long.

    Clients are told apart by the address our reverse proxy adds at the end of
    X-Forwarded-For. Without a proxy anybody can invent that header, so there is
    also a larger limit on the address the connection really comes from.

    The failures live in memory: the service must run in a single process.
    """

    SECONDS = 300
    PER_CLIENT = 30
    PER_CONNECTION_ADDRESS = 300

    def __init__(self):
        self.failed = deque()  # (when, connection address, client)
        self.lock = Lock()

    def attempt(self, check):
        """The result of `check`, or None when this client has to wait."""
        address = request.remote_addr
        client = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or address
        # One at a time: requests sent together would all pass the count.
        with self.lock:
            now = time.monotonic()
            while self.failed and self.failed[0][0] <= now - self.SECONDS:
                self.failed.popleft()
            same_address = [who for _, where, who in self.failed if where == address]
            if (
                same_address.count(client) >= self.PER_CLIENT
                or len(same_address) >= self.PER_CONNECTION_ADDRESS
            ):
                return None
            result = check()
            if not result:
                self.failed.append((now, address, client))
            return result


pin_limit = FailureLimit()
TOO_MANY_ATTEMPTS = {"msg": "Too many failed attempts, try again in a few minutes"}, 429
