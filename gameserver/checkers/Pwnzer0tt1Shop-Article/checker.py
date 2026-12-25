#!/usr/bin/env python3

import random

import checklib
import names
from store_utils import (
    buy_article, get_article, login_user, logout_user, random_string, register_user,
    sell_article, token_login, user_info,
)


def check_sla():
    username = random_string()
    password = random_string()
    user = register_user(username, password, names.email_gen())

    title = names.get_random_name()
    description = random_string()
    price = random.randint(1, 100)
    secret = random_string()
    article_id = sell_article(title, description, price, secret)["id"]

    article = get_article(article_id)
    if article is None:
        checklib.quit(checklib.Status.ERROR, "Added article not found")
    if (
        article["title"] != title
        or article["description"] != description
        or article["price"] != price
    ):
        checklib.quit(checklib.Status.ERROR, "Article data mismatch")

    # Auth test
    logout_user()
    token_login(user["token"])
    logout_user()
    login_user(username, password)
    logout_user()

    buyer = register_user(random_string(), random_string(), names.email_gen())
    if not buy_article(article_id):
        checklib.quit(checklib.Status.ERROR, "Failed to buy article")
    if user_info()["wallet"] != buyer["wallet"] - price:
        checklib.quit(checklib.Status.ERROR, "Wallet not updated correctly")

    article = get_article(article_id)
    if article is None or article.get("secret") != secret:
        checklib.quit(checklib.Status.ERROR, "Article secret mismatch")


def put_flag(flag):
    password = random_string()
    user = register_user(random_string(), password, names.email_gen())
    article = sell_article(
        names.get_random_name(), names.get_random_name(), random.randint(1000, 1000000), flag
    )
    checklib.save_flag_data(flag, {"article": article, "user": {**user, "password": password}})
    checklib.post_flag_id({"article_id": article["id"]})


def get_flag(flag):
    flag_data = checklib.get_flag_data(flag)
    user = flag_data["user"]

    login_user(user["username"], user["password"])
    article = get_article(flag_data["article"]["id"])
    if article is None:
        checklib.quit(checklib.Status.DOWN, "Article not found")
    if article.get("secret") != flag:
        checklib.quit(checklib.Status.DOWN, "No flag in article secret")


if __name__ == "__main__":
    checklib.run(check_sla, put_flag, get_flag)
