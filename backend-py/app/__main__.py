from __future__ import annotations

import uvicorn

from app.config import Settings


def main() -> None:
    settings = Settings.from_env()
    # The host is validated in Settings: only loopback 127.0.0.1 is allowed.
    # One process, no reloader. Low-memory hosts get stricter concurrency and
    # quieter access logging while keeping the same loopback-only server.
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        limit_concurrency=32 if settings.low_memory else 200,
        timeout_keep_alive=2 if settings.low_memory else 5,
        access_log=not settings.low_memory,
        log_level="warning" if settings.low_memory else "info",
    )


if __name__ == "__main__":
    main()
