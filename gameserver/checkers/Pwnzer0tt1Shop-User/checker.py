#!/usr/bin/env python3

import random

import checklib
import names
from store_utils import (
    donate_user, login_user, logout_user, random_string, register_user, token_login, user_info,
)


def check_sla():
    username = random_string()
    email = names.email_gen()
    user = register_user(username, random_string(), email)

    donation = random.randint(1, 100)
    donate_user(donation)

    updated_user = user_info()
    if updated_user["wallet"] != user["wallet"] - donation:
        checklib.quit(checklib.Status.ERROR, "Wallet not updated correctly")
    if updated_user["username"] != username or updated_user["email"] != email:
        checklib.quit(checklib.Status.ERROR, "User data mismatch")

    logout_user()
    token_login(user["token"])


def put_flag(flag):
    username = random_string()
    password = random_string()
    user = register_user(username, password, flag)
    checklib.save_flag_data(flag, {**user, "password": password})
    checklib.post_flag_id({"username": username})


def get_flag(flag):
    user = checklib.get_flag_data(flag)

    if login_user(user["username"], user["password"])["email"] != flag:
        checklib.quit(checklib.Status.ERROR, "Flag mismatch")
    logout_user()
    if token_login(user["token"])["email"] != flag:
        checklib.quit(checklib.Status.ERROR, "Flag mismatch")


if __name__ == "__main__":
    checklib.run(check_sla, put_flag, get_flag)
