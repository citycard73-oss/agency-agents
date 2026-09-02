"""Minimal Tuya OpenAPI client (signature algorithm v2).

Only the handful of endpoints the energy collector needs are implemented:
device discovery, status reads, device specifications and command sending.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlencode, urlparse

import requests

EMPTY_BODY_HASH = hashlib.sha256(b"").hexdigest()
TOKEN_SAFETY_MARGIN = 60  # refresh a minute before the token actually expires


class TuyaApiError(RuntimeError):
    """Raised when the Tuya cloud rejects a request."""

    def __init__(self, code: Any, msg: str, path: str) -> None:
        super().__init__(f"Tuya API error {code} on {path}: {msg}")
        self.code = code
        self.msg = msg
        self.path = path


def canonical_path(path: str, params: dict[str, Any] | None) -> str:
    """Path plus sorted query string, exactly as it must be signed and sent."""
    if not params:
        return path
    items = sorted((k, v) for k, v in params.items() if v is not None)
    return f"{path}?{urlencode(items)}"


def string_to_sign(method: str, path_with_query: str, body: str) -> str:
    body_hash = EMPTY_BODY_HASH if not body else hashlib.sha256(body.encode()).hexdigest()
    # Tuya's v2 scheme: method, body hash, signature headers (unused), URL.
    return f"{method.upper()}\n{body_hash}\n\n{path_with_query}"


def sign(secret: str, message: str) -> str:
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest().upper()


class TuyaClient:
    """Talks to one Tuya data centre with one project's credentials."""

    def __init__(
        self,
        access_id: str,
        access_secret: str,
        endpoint: str,
        session: requests.Session | None = None,
        timeout: int = 15,
    ) -> None:
        self.access_id = access_id
        self.access_secret = access_secret
        self.endpoint = endpoint.rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    # -- authentication ---------------------------------------------------
    def token(self) -> str:
        if self._token and time.time() < self._token_expires_at:
            return self._token
        result = self._request("GET", "/v1.0/token", params={"grant_type": 1}, authed=False)
        self._token = result["access_token"]
        self._token_expires_at = time.time() + int(result.get("expire_time", 7200)) - TOKEN_SAFETY_MARGIN
        return self._token

    # -- transport --------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: Any | None = None,
        authed: bool = True,
    ) -> Any:
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        path_with_query = canonical_path(path, params)
        timestamp = str(int(time.time() * 1000))

        access_token = self.token() if authed else ""
        message = self.access_id + access_token + timestamp + string_to_sign(method, path_with_query, payload)

        headers = {
            "client_id": self.access_id,
            "sign": sign(self.access_secret, message),
            "t": timestamp,
            "sign_method": "HMAC-SHA256",
            "Content-Type": "application/json",
        }
        if authed:
            headers["access_token"] = access_token

        response = self.session.request(
            method.upper(),
            self.endpoint + path_with_query,
            headers=headers,
            data=payload.encode() if payload else None,
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("success"):
            raise TuyaApiError(data.get("code"), data.get("msg", "unknown error"), urlparse(path).path)
        return data.get("result")

    # -- device endpoints -------------------------------------------------
    def list_devices(self, uid: str | None = None, page_size: int = 100) -> list[dict[str, Any]]:
        """All devices visible to the project, or those of one app account."""
        if uid:
            return self._request("GET", f"/v1.0/users/{uid}/devices") or []

        devices: list[dict[str, Any]] = []
        last_row_key = None
        while True:
            params: dict[str, Any] = {"size": page_size}
            if last_row_key:
                params["last_row_key"] = last_row_key
            result = self._request("GET", "/v1.0/iot-01/associated-users/devices", params=params) or {}
            devices.extend(result.get("devices", []))
            if not result.get("has_more"):
                break
            last_row_key = result.get("last_row_key")
            if not last_row_key:
                break
        return devices

    def device(self, device_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1.0/devices/{device_id}")

    def status(self, device_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/v1.0/devices/{device_id}/status") or []

    def specification(self, device_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1.0/devices/{device_id}/specifications") or {}

    def send_commands(self, device_id: str, commands: list[dict[str, Any]]) -> Any:
        return self._request(
            "POST", f"/v1.0/devices/{device_id}/commands", body={"commands": commands}
        )
