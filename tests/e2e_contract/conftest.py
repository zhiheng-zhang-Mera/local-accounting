from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import pytest

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "e2e: black-box HTTP contract test shared by Python and Go backends"
    )


@pytest.fixture(scope="session")
def base_url() -> str:
    return os.environ.get("ACCOUNTING_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


@pytest.fixture(scope="session")
def client(base_url: str) -> Iterator[httpx.Client]:
    # Tests use only HTTP: no imports from backend-py, so the same suite runs
    # unchanged against the future Phase 4 Go executable.
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http
