from __future__ import annotations

import httpx
import pytest


@pytest.mark.e2e
def test_health_matches_frozen_contract(client: httpx.Client) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "status": "ok",
        "service": "local-accounting",
        "api_version": "1.1.0",
        "schema_version": "3",
    }


@pytest.mark.e2e
def test_unknown_v1_route_is_json_404_not_a_spa_fallback(client: httpx.Client) -> None:
    response = client.get("/api/v1/__contract_probe_that_does_not_exist__")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    payload = response.json()
    assert "error" in payload
    assert isinstance(payload["error"]["code"], str)
    assert isinstance(payload["error"]["message"], str)
