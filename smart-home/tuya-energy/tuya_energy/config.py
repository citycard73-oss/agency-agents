"""Configuration for the Tuya energy collector.

Credentials come from environment variables (optionally seeded from a .env
file next to the project or in the current directory) so that nothing secret
ever lands in the repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Tuya data-centre endpoints. Pick the one your Smart Life account lives in.
REGIONS = {
    "eu": "https://openapi.tuyaeu.com",
    "us": "https://openapi.tuyaus.com",
    "cn": "https://openapi.tuyacn.com",
    "in": "https://openapi.tuyain.com",
}

DEFAULT_REGION = "eu"
DEFAULT_DB = "tuya_energy.db"
DEFAULT_INTERVAL = 30


class ConfigError(RuntimeError):
    """Raised when mandatory credentials are missing or malformed."""


def load_dotenv(*candidates: Path) -> None:
    """Load KEY=VALUE lines from the first .env file that exists.

    Existing environment variables always win, so an explicit export or a
    systemd EnvironmentFile is never overridden by a stale file.
    """
    paths = list(candidates) or [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]
    for path in paths:
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip("'\"")
            os.environ.setdefault(key, value)
        return


@dataclass(frozen=True)
class Config:
    access_id: str
    access_secret: str
    endpoint: str
    uid: str | None = None
    db_path: str = DEFAULT_DB
    interval: int = DEFAULT_INTERVAL

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        access_id = env.get("TUYA_ACCESS_ID", "").strip()
        access_secret = env.get("TUYA_ACCESS_SECRET", "").strip()
        if not access_id or not access_secret:
            raise ConfigError(
                "TUYA_ACCESS_ID / TUYA_ACCESS_SECRET are not set. "
                "Copy .env.example to .env and fill in the credentials from "
                "iot.tuya.com -> Cloud -> Development -> your project."
            )

        region = env.get("TUYA_REGION", DEFAULT_REGION).strip().lower()
        endpoint = env.get("TUYA_ENDPOINT", "").strip() or REGIONS.get(region, "")
        if not endpoint:
            raise ConfigError(
                f"Unknown TUYA_REGION={region!r}. Use one of {sorted(REGIONS)} "
                "or set TUYA_ENDPOINT explicitly."
            )

        try:
            interval = int(env.get("TUYA_INTERVAL", DEFAULT_INTERVAL))
        except ValueError as exc:
            raise ConfigError("TUYA_INTERVAL must be an integer (seconds)") from exc
        if interval < 5:
            raise ConfigError("TUYA_INTERVAL below 5s will hit Tuya rate limits")

        return cls(
            access_id=access_id,
            access_secret=access_secret,
            endpoint=endpoint.rstrip("/"),
            uid=env.get("TUYA_UID", "").strip() or None,
            db_path=env.get("TUYA_DB", DEFAULT_DB).strip() or DEFAULT_DB,
            interval=interval,
        )
