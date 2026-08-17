from fastapi.testclient import TestClient

from hermes_cli import web_server
from hermes_cli.dashboard_auth.principal import AuthenticatedPrincipal


def test_ssh_ownership_endpoint_requires_token_and_returns_exact_nonce(monkeypatch):
    token = "t" * 64
    nonce = "0123456789abcdef"
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", token)
    monkeypatch.setattr(web_server, "_SSH_OWNER_NONCE", nonce)
    monkeypatch.setattr(web_server, "_SSH_AUTHENTICATED_PRINCIPAL", None)
    web_server.app.state.auth_required = False
    client = TestClient(web_server.app, base_url="http://127.0.0.1")

    assert client.get("/api/ssh/ownership").status_code == 401
    response = client.get(
        "/api/ssh/ownership",
        headers={"X-Hermes-Session-Token": token},
    )
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "sshOwnerNonce": nonce,
        "protocolVersion": 1,
    }


def test_ssh_ownership_endpoint_is_absent_without_owner_nonce(monkeypatch):
    token = "t" * 64
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", token)
    monkeypatch.setattr(web_server, "_SSH_OWNER_NONCE", None)
    web_server.app.state.auth_required = False
    client = TestClient(web_server.app, base_url="http://127.0.0.1")

    response = client.get(
        "/api/ssh/ownership",
        headers={"X-Hermes-Session-Token": token},
    )
    assert response.status_code == 404


def test_ssh_ownership_endpoint_returns_same_public_principal_as_ws(monkeypatch):
    token = "t" * 64
    nonce = "0123456789abcdef"
    principal = AuthenticatedPrincipal(
        author_id="sam",
        display_name="Sam",
        profile_key="sam",
        provider="desktop-ssh",
        subject="b" * 32,
    )
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", token)
    monkeypatch.setattr(web_server, "_SSH_OWNER_NONCE", nonce)
    monkeypatch.setattr(web_server, "_SSH_AUTHENTICATED_PRINCIPAL", principal)
    web_server.app.state.auth_required = False
    client = TestClient(web_server.app, base_url="http://127.0.0.1")

    response = client.get(
        "/api/ssh/ownership",
        headers={"X-Hermes-Session-Token": token},
    )
    assert response.status_code == 200
    assert response.json()["principal"] == principal.public_dict()
    assert "subject" not in response.json()["principal"]
