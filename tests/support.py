import re
import secrets

from werkzeug.security import generate_password_hash

SAMPLE = secrets.token_urlsafe(24)
HASH = generate_password_hash(SAMPLE)
ASSET = {"asset_type": "server", "ip_address": "192.0.2.1", "platform": "linux"}


def token(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text)[1]


def login(client, username="alice"):
    response = client.post(
        "/login",
        data={
            "username": username,
            "password": SAMPLE,
            "csrf_token": token(client.get("/login")),
        },
    )
    assert response.status_code == 302 and response.location == "/"
    return token(client.get("/"))
