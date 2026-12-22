from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def repo_root() -> Path:
    """Return the repository root from backend-py/app/config.py."""
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True, slots=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    contracts_dir: Path
    seeds_dir: Path
    frontend_dir: Path
    low_memory: bool

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        root = repo_root()
        host = env.get("ACCOUNTING_HOST", LOOPBACK_HOST).strip()
        if host != LOOPBACK_HOST:
            raise ValueError(
                f"ACCOUNTING_HOST must be {LOOPBACK_HOST}; LAN/public binding is forbidden"
            )
        try:
            port = int(env.get("ACCOUNTING_PORT", str(DEFAULT_PORT)))
        except ValueError as exc:
            raise ValueError("ACCOUNTING_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ValueError("ACCOUNTING_PORT must be between 1 and 65535")

        data_dir = Path(env.get("ACCOUNTING_DATA_DIR", str(root / "data"))).expanduser()
        if not data_dir.is_absolute():
            data_dir = root / data_dir
        contracts_dir = Path(
            env.get("ACCOUNTING_CONTRACTS_DIR", str(root / "contracts"))
        ).expanduser()
        seeds_dir = Path(env.get("ACCOUNTING_SEEDS_DIR", str(root / "seeds"))).expanduser()
        frontend_dir = Path(
            env.get("ACCOUNTING_FRONTEND_DIR", str(root / "frontend" / "dist"))
        ).expanduser()
        if not frontend_dir.is_absolute():
            frontend_dir = root / frontend_dir
        low_memory = env.get("ACCOUNTING_LOW_MEMORY", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        return cls(
            host=host,
            port=port,
            data_dir=data_dir.resolve(),
            contracts_dir=contracts_dir.resolve(),
            seeds_dir=seeds_dir.resolve(),
            frontend_dir=frontend_dir.resolve(),
            low_memory=low_memory,
        )

    @property
    def schema_path(self) -> Path:
        return self.contracts_dir / "schema.sql"

    @property
    def openapi_path(self) -> Path:
        return self.contracts_dir / "openapi.yaml"
