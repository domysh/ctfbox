import hashlib
import json
import os
import sys
import time
import traceback
from enum import Enum

import requests

TOKEN = os.getenv("TOKEN")
SERVICE = os.getenv('SERVICE')

# Where the game server answers. On the machine running the game server this is
# the loopback alias; on a distributed checker node it is the game server
# address inside the game network.
API = os.getenv('CTFBOX_API', 'http://flagid:8081').rstrip('/')

os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), SERVICE))

class Status(Enum):
    OK = 101
    DOWN = 104
    ERROR = 110
    # Something of ours is broken, not the service: the round does not count for
    # the SLA of the team. It is the 1337 of the game server, in one byte.
    CRITICAL = 1337 & 0xff

class Action(Enum):
    CHECK_SLA = 'CHECK_SLA'
    PUT_FLAG = 'PUT_FLAG'
    GET_FLAG = 'GET_FLAG'

    def __str__(self):
        return str(self.value)

def _call_api(method:str, path:str, **kwargs):
    """Calls the game server, insisting a little when it does not answer."""
    for attempt in range(3):
        try:
            response = requests.request(method, f'{API}{path}', timeout=5, **kwargs)
            break
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt == 2:
                quit(Status.CRITICAL, 'Checker error', f'The game server does not answer: {exc}')
            time.sleep(1)
    if not response.ok:
        # Not CRITICAL: what we send comes from the service too, and a team must
        # not be able to get its rounds discarded by making it unacceptable.
        quit(Status.ERROR, 'Checker error', f'The game server refused {path}: {response.status_code} {response.text}')
    return response

def _flag_data_path(flag:str):
    return f'flag_ids/flag_{hashlib.sha256(flag.encode()).hexdigest()}.txt'

def save_flag_data(flag:str, data):
    """Stores whatever the checker needs to find the flag back later.

    The data is kept on the game server so that PUT_FLAG and GET_FLAG of the
    same flag can run on two different checker machines. Without a game server
    (checkertest.py) it stays in a local file.
    """
    if TOKEN:
        _call_api('POST', '/flagData', json={'token': TOKEN, 'flag': flag, 'data': data})
        return
    os.makedirs('flag_ids', exist_ok=True)
    with open(_flag_data_path(flag), 'w') as f:
        json.dump(data, f)

def get_flag_data(flag:str):
    if TOKEN:
        return _call_api('GET', '/flagData', params={'token': TOKEN, 'flag': flag}).json()['data']
    with open(_flag_data_path(flag), 'r') as f:
        return json.load(f)

def get_host():
    return os.environ['TEAM_IP']

def get_data():
    data = {
        'action': os.environ['ACTION'],
        'teamId': os.environ['TEAM_ID'],
        'round': os.environ['ROUND'],
        'host': get_host()
    }

    if data['action'] in (Action.PUT_FLAG.name, Action.GET_FLAG.name):
        data['flag'] = os.environ['FLAG']

    return data


def quit(exit_code, comment='', debug=''):
    if isinstance(exit_code, Status):
        exit_code = exit_code.value

    print(comment)
    print(debug, file=sys.stderr)
    sys.exit(exit_code)


def post_flag_id(flag_id):
    if os.getenv('PRINT_FLAG_ID'):
        print(f"Flag ID: {flag_id}")
        return
    _call_api('POST', '/postFlagId', json={
        'token': TOKEN,
        'serviceId': SERVICE,
        'teamId': get_host(),
        'round': int(os.environ['ROUND']),
        'flagId': flag_id
    })


def run(check_sla, put_flag, get_flag):
    """Runs the action the game server asked for: the ones that return passed.

    `put_flag` and `get_flag` receive the flag.
    """
    data = get_data()
    try:
        if data['action'] == Action.CHECK_SLA.name:
            check_sla()
        elif data['action'] == Action.PUT_FLAG.name:
            put_flag(data['flag'])
        elif data['action'] == Action.GET_FLAG.name:
            get_flag(data['flag'])
        else:
            quit(Status.CRITICAL, 'Checker error', f"Unknown action {data['action']}")
    except requests.RequestException as exc:
        quit(Status.DOWN, 'Request error', str(exc))
    except Exception:
        # The service answered with something the checker did not expect.
        quit(Status.ERROR, 'Unexpected response', traceback.format_exc())
    quit(Status.OK)
