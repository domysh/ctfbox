from flask import Blueprint, send_file
from flask_jwt_extended import create_access_token, get_jwt_identity, jwt_required

from utils import (
    TOO_MANY_ATTEMPTS, json_field, load_config_data, load_pins, pin_limit, same_secret,
    wireguard_path,
)

user_blueprint = Blueprint("user", __name__)


def current_profile():
    """Team id and profile number of the caller, None when it is the admin."""
    identity = get_jwt_identity()
    if identity == "admin":
        return None
    _, team_id, profile_id = identity.split("_")
    return int(team_id), int(profile_id)


@user_blueprint.route("/login", methods=["POST"])
def user_login():
    given = json_field("pin")
    pin = pin_limit.attempt(
        lambda: next((pin for pin in load_pins() if same_secret(given, pin["pin"])), False)
    )
    if pin is None:
        return TOO_MANY_ATTEMPTS
    if not pin:
        return {"msg": "Invalid pin"}, 401
    identity = f"user_{pin['team_id']}_{pin['profile_id']}"
    return {"access_token": create_access_token(identity=identity)}


@user_blueprint.route("/team", methods=["GET"])
@jwt_required()
def get_team_info():
    profile = current_profile()
    if profile is None:
        return {"msg": "Forbidden: This endpoint is for users only"}, 403

    team_id, profile_id = profile
    team = next((team for team in load_config_data()["teams"] if team["id"] == team_id), None)
    if team is None:
        return {"msg": "Team not found"}, 404

    return {
        "id": team["id"],
        "team_name": team["name"],
        "profile": profile_id,
        "token": team["token"],
    }


@user_blueprint.route("/download_config/", methods=["GET"])
@jwt_required()
def download_config():
    profile = current_profile()
    if profile is None:
        return {"msg": "Forbidden: This endpoint is for users only"}, 403

    team_id, profile_id = profile
    name = f"team{team_id}-{profile_id}.conf"
    try:
        return send_file(wireguard_path(team_id, name), as_attachment=True, download_name=name)
    except FileNotFoundError:
        return {"msg": "Config file not found"}, 404
