from fastapi.testclient import TestClient

from model_router.app import create_app
from model_router.config import Backend, Route, RouterConfig, ServerConfig


def config(key=None):
    backend = Backend("remote", "openrouter", "https://example.test/v1")
    return RouterConfig(ServerConfig("127.0.0.1", 8080, key), {"Stable": Route("Stable", backend, "vendor/model")})


def test_health_models_and_request_id():
    with TestClient(create_app(config())) as client:
        health = client.get("/healthz")
        models = client.get("/v1/models")
    assert health.json() == {"status": "ok"}
    assert health.headers["x-request-id"]
    assert models.json()["data"][0]["id"] == "Stable"


def test_optional_authentication():
    with TestClient(create_app(config("router-secret"))) as client:
        assert client.get("/v1/models").status_code == 401
        assert client.get("/v1/models", headers={"Authorization": "Bearer router-secret"}).status_code == 200


def test_non_ascii_bearer_is_401_not_500():
    # Starlette decodes headers latin-1, so a non-ASCII bearer token reaches
    # the compare. hmac.compare_digest(str, str) raised TypeError on these;
    # the fix compares encoded bytes (B-1).
    with TestClient(create_app(config("router-secret"))) as client:
        response = client.get("/v1/models", headers={"Authorization": "Bearer caf\xe9".encode("latin-1")})
    assert response.status_code == 401
    assert response.json()["error"]["type"] == "model_router_error"


def test_unknown_alias_openai_error():
    with TestClient(create_app(config())) as client:
        response = client.post("/v1/chat/completions", json={"model": "Missing"})
    assert response.status_code == 404
    assert response.json()["error"]["type"] == "model_router_error"
