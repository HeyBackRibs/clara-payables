from payables.seed import DEMO_PASSWORD, DEMO_USERS

API = "/api/demo/v1"


def login(client, role="operator", *, email=None):
    token = client.get(f"{API}/session").json["csrf_token"]
    signed_in = client.post(
        f"{API}/login",
        headers={"X-CSRF-Token": token},
        json={
            "email": email or DEMO_USERS[role][1],
            "password": DEMO_PASSWORD,
            "role": role,
        },
    )
    assert signed_in.status_code == 200, signed_in.text
    return {"X-CSRF-Token": signed_in.json["csrf_token"]}
