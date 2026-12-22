from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import LOOPBACK_HOST, Settings, repo_root
from app.main import create_app


def test_health_contract_smoke() -> None:
    client = TestClient(create_app())
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "local-accounting",
        "api_version": "1.1.0",
        "schema_version": "3",
    }


def test_settings_only_allow_loopback_binding(monkeypatch) -> None:
    monkeypatch.setenv("ACCOUNTING_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="LAN/public binding is forbidden"):
        Settings.from_env()
    monkeypatch.setenv("ACCOUNTING_HOST", LOOPBACK_HOST)
    monkeypatch.delenv("ACCOUNTING_PORT", raising=False)
    settings = Settings.from_env()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.data_dir == repo_root() / "data"
    assert settings.low_memory is False


def test_settings_rejects_invalid_port() -> None:
    with pytest.raises(ValueError, match="between 1 and 65535"):
        Settings.from_env({"ACCOUNTING_HOST": "127.0.0.1", "ACCOUNTING_PORT": "70000"})


def test_unknown_v1_route_uses_error_envelope() -> None:
    client = TestClient(create_app())
    response = client.get("/api/v1/__does_not_exist__")
    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "NOT_FOUND", "message": "Not Found"},
    }


def test_low_memory_environment_flag() -> None:
    settings = Settings.from_env(
        {
            "ACCOUNTING_HOST": "127.0.0.1",
            "ACCOUNTING_LOW_MEMORY": "true",
        }
    )
    assert settings.low_memory is True


def test_built_frontend_is_served_but_api_404_remains_json(tmp_path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><html lang="zh-CN"><body><script src="/assets/app.js"></script></body></html>',
        encoding="utf-8",
    )
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")

    client = TestClient(create_app(dist))
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.text.startswith("<!doctype html>")
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/api/v1/health").json()["api_version"] == "1.1.0"
    missing = client.get("/api/v1/__missing__")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
