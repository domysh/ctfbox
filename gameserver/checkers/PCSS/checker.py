#!/usr/bin/env python3

import os
import random
import string
from contextlib import contextmanager

os.environ["PWNLIB_NOTERM"] = "1"  # read by pwntools while it is imported

from pwn import context, remote  # noqa: E402

import checklib  # noqa: E402

context.timeout = 5
context.log_level = "critical"  # it logs on stdout, where our own message goes

PORT = 3000


def random_string(length):
    return "".join(random.choices(string.ascii_letters + string.digits, k=length))


@contextmanager
def step(what: str):
    """Whatever goes wrong while talking to the service means it is down."""
    try:
        yield
    except Exception as e:
        checklib.quit(checklib.Status.DOWN, f"Cannot {what}", repr(e))


class CatStorage:
    def __init__(self):
        with step("connect"):
            self.conn = remote(checklib.get_host(), PORT)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.conn.close()

    def wait_prompt(self):
        # pwntools returns nothing, instead of raising, when the time is over.
        prompt = self.conn.recvuntil(b":")
        if not prompt:
            raise TimeoutError("the service stopped answering")
        return prompt

    def send(self, line: str):
        self.wait_prompt()
        self.conn.sendline(line.encode())

    def create_db(self) -> tuple[str, str]:
        with step("create db"):
            self.send("1")
            self.wait_prompt()
            db_name = self.conn.recvline().decode().strip()
            self.wait_prompt()
            token = self.conn.recvline().decode().strip()
        return db_name, token

    def login(self, token: str):
        with step("login"):
            self.send("2")
            self.send(token)

    def create_file(self, file_name: str, content: str):
        with step("create file"):
            self.send("2")
            self.send(file_name)
            self.send(content)
            # The file is there only once the menu is back: closing the
            # connection before that can kill the service while it writes.
            self.conn.unrecv(self.wait_prompt())

    def read_file(self, file_name: str) -> str:
        with step("read file"):
            self.send("1")
            self.send(file_name)
            self.wait_prompt()
            self.conn.recvline()
            return self.conn.recvline().decode().strip()


def check_sla():
    file_name = random_string(32)
    content = random_string(32)
    with CatStorage() as cat:
        _, token = cat.create_db()
        cat.create_file(file_name, content)

    with CatStorage() as cat:
        cat.login(token)
        if content not in cat.read_file(file_name):
            checklib.quit(checklib.Status.DOWN, "Invalid file content")


def put_flag(flag):
    file_name = random_string(random.randint(10, 16))
    with CatStorage() as cat:
        db_name, token = cat.create_db()
        cat.create_file(file_name, flag)

    checklib.save_flag_data(flag, {"db_name": db_name, "token": token, "file_name": file_name})
    checklib.post_flag_id({"db_name": db_name, "filename": file_name})


def get_flag(flag):
    flag_data = checklib.get_flag_data(flag)
    with CatStorage() as cat:
        cat.login(flag_data["token"])
        if flag not in cat.read_file(flag_data["file_name"]):
            checklib.quit(checklib.Status.DOWN, "Flag not found")


if __name__ == "__main__":
    checklib.run(check_sla, put_flag, get_flag)
