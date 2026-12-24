#!/usr/bin/env python3
"""Runs the three actions of a checker, in order, against a service."""

import argparse
import os
import random
import string
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

OK = 101
TIMEOUT = 30

STATUS_NAMES = {
    OK: "\033[32mOK\033[0m",
    104: "\033[31mDOWN\033[0m",
    110: "\033[1;31mERROR\033[0m",
    1337 & 0xFF: "\033[35mCRITICAL (the checker failed, not the service)\033[0m",
}


def gen_flag():
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=31)) + "="


def run_checker(args, action, flag):
    """True when the action passed. The checker prints straight to the terminal."""
    print(f"\n{'-' * 50}\n{action}\n{'-' * 50}", flush=True)
    env = {
        **os.environ,
        "ACTION": action,
        "TEAM_ID": args.team_id,
        "TEAM_IP": args.team_ip,
        "ROUND": args.round,
        "FLAG": flag,
        "SERVICE": args.service,
        "TERM": "xterm",
        "PRINT_FLAG_ID": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, [os.getenv("PYTHONPATH"), str(HERE)])),
    }
    # With a token the flag data would go to a game server.
    env.pop("TOKEN", None)
    try:
        status = subprocess.run(
            [sys.executable, "checker.py"], env=env, cwd=HERE / args.service, timeout=TIMEOUT
        ).returncode
    except subprocess.TimeoutExpired:
        print(f"{action}: killed after {TIMEOUT} seconds, the service is probably down")
        return False
    print(f"{action}: {STATUS_NAMES.get(status, f'unknown exit code {status}')}")
    return status == OK


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", help="Name of the service to test")
    parser.add_argument(
        "--team-ip", help="IP of the team to test", default=os.getenv("TEAM_IP", "127.0.0.1")
    )
    parser.add_argument("--team-id", help="ID of the team to test", default="1")
    parser.add_argument("--round", help="Round number", default="1")
    args = parser.parse_args()

    if not (HERE / args.service / "checker.py").exists():
        parser.error(f"there is no checker for {args.service}")

    print(f"Testing service {args.service} at {args.team_ip}")
    flag = gen_flag()
    for action in ("CHECK_SLA", "PUT_FLAG", "GET_FLAG"):
        if not run_checker(args, action, flag):
            sys.exit(f"\nTests FAILED for service {args.service}")
    print(f"\nAll tests PASSED for service {args.service}")


if __name__ == "__main__":
    main()
