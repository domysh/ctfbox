import os

from flask import Flask, send_from_directory
from flask_jwt_extended import JWTManager
from werkzeug.exceptions import NotFound

from admin import admin_blueprint
from user import user_blueprint
from utils import BASE_DIR, DEBUG, load_config_data

frontend_folder = os.path.join(BASE_DIR, "../frontend/dist" if DEBUG else "frontend")

app = Flask(__name__)
app.config["JWT_SECRET_KEY"] = load_config_data()["gameserver_token"]
app.config["JWT_ACCESS_TOKEN_EXPIRES"] = False
JWTManager(app)

app.register_blueprint(admin_blueprint, url_prefix="/api/admin")
app.register_blueprint(user_blueprint, url_prefix="/api/user")


@app.after_request
def allow_vite_dev_server(response):
    if DEBUG:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return response


@app.route("/")
@app.route("/<path:path>")
def frontend(path="index.html"):
    try:
        return send_from_directory(frontend_folder, path)
    except NotFound:
        # A page of the single page application: the router of the frontend knows it.
        return send_from_directory(frontend_folder, "index.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=4040, debug=DEBUG)
