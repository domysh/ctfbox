"""Client of the Pwnzer0tt1Shop API, shared by the checkers of its two services."""

import random
import string

import checklib
import requests

BASE_URL = f"http://{checklib.get_host()}:80/api"

session = requests.Session()


def random_string():
    return "".join(random.choices(string.ascii_letters + string.digits, k=24))


def api(method: str, path: str, what: str, accept=(200,), **kwargs):
    resp = session.request(method, BASE_URL + path, timeout=10, **kwargs)
    if resp.status_code not in accept:
        checklib.quit(checklib.Status.DOWN, f"Bad {what} status code: {resp.status_code}")
    return resp


def get_article(article_id: int):
    articles = api("GET", "/articles", "article list").json()
    return next((article for article in articles if article["id"] == article_id), None)


def register_user(username: str, password: str, email: str):
    data = {"username": username, "password": password, "email": email}
    return api("POST", "/register", "register", json=data).json()["user"]


def user_info():
    return api("GET", "/user", "user info").json()


def login_user(username: str, password: str):
    data = {"username": username, "password": password}
    return api("POST", "/login", "login", json=data).json()["user"]


def token_login(token: str):
    return api("POST", "/login/token", "token login", json={"token": token}).json()["user"]


def logout_user():
    api("POST", "/logout", "logout")


def donate_user(amount: int):
    api("POST", "/donate", "donate", json={"price": amount})


def sell_article(title: str, description: str, price: float, secret: str):
    data = {"title": title, "description": description, "price": price, "secret": secret}
    return api("POST", "/sell", "sell", accept=(200, 201), json=data).json()["article"]


def buy_article(article_id: int) -> bool:
    return api("POST", f"/store/{article_id}/buy", "buy", accept=(200, 400)).status_code == 200
