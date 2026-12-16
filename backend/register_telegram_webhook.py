"""Register the AutoCheck Telegram webhook from environment variables.

Run once after the public HTTPS API endpoint is deployed:
    python -m backend.register_telegram_webhook
"""
from __future__ import annotations

import json
import os
import re
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


def register_webhook() -> dict:
    token = _required("TELEGRAM_BOT_TOKEN")
    secret = _required("TELEGRAM_WEBHOOK_SECRET")
    webhook_url = _required("TELEGRAM_WEBHOOK_URL")

    parsed = urlparse(webhook_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.path.rstrip("/") != "/telegram/webhook"
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise RuntimeError(
            "TELEGRAM_WEBHOOK_URL must be an HTTPS URL ending in /telegram/webhook"
        )
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
        raise RuntimeError("TELEGRAM_WEBHOOK_SECRET must use 1 to 256 letters, digits, underscores or hyphens")

    payload = json.dumps({
        "url": webhook_url,
        "secret_token": secret,
        "allowed_updates": ["message", "pre_checkout_query"],
        "drop_pending_updates": False,
        "max_connections": 40,
    }).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{token}/setWebhook",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError("Telegram webhook registration request failed") from error

    if not isinstance(result, dict) or result.get("ok") is not True:
        description = (
            result.get("description", "Telegram rejected webhook registration")
            if isinstance(result, dict)
            else "Telegram returned an invalid response"
        )
        raise RuntimeError(description)
    return result.get("result") or {}


def main() -> None:
    result = register_webhook()
    print(
        "Telegram webhook registered: "
        f"url={result.get('url', 'configured')}, "
        f"pending_update_count={result.get('pending_update_count', 'unknown')}"
    )


if __name__ == "__main__":
    main()
