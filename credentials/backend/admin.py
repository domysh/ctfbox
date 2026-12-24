from flask import Blueprint, jsonify
from flask_jwt_extended import create_access_token, get_jwt_identity, jwt_required

from utils import json_field, load_config_data, load_pins, same_secret

admin_blueprint = Blueprint("admin", __name__)


@admin_blueprint.route("/login", methods=["POST"])
def admin_login():
    # No limit on the attempts here: this secret is too long to be guessed.
    if not same_secret(json_field("token"), load_config_data()["gameserver_token"]):
        return {"msg": "Invalid credentials"}, 401
    return {"access_token": create_access_token(identity="admin")}


@admin_blueprint.route("/teams", methods=["GET"])
@jwt_required()
def get_teams():
    if get_jwt_identity() != "admin":
        return {"msg": "Forbidden: Admin access required"}, 403

    pins = load_pins()
    return jsonify([
        {
            "id": team["id"],
            "name": team["name"],
            "pins": [
                {"pin": pin["pin"], "profile": pin["profile_id"]}
                for pin in pins if pin["team_id"] == team["id"]
            ],
        }
        for team in load_config_data()["teams"] if not team["nop"]
    ])
