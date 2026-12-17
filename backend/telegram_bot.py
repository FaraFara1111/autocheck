"""Telegram webhook adapter for AutoCheck.

The bot uses Telegram's HTTPS webhook API and never exposes provider credentials.
"""
from __future__ import annotations

import hashlib
import json
from contextvars import ContextVar
import logging
import os
import urllib.error
import urllib.request
import time
from typing import Any

try:
    from .auth import (
        claim_telegram_update,
        get_or_create_telegram_account,
        get_telegram_account,
        get_telegram_update_response,
        get_telegram_delivery_progress,
        save_telegram_delivery_progress,
        mark_telegram_update_ignored,
        save_telegram_update_response,
    )
    from .wallet import get_wallet_balance
    from .wallet_charges import get_charged_report
except ImportError:
    from auth import (
        claim_telegram_update,
        get_or_create_telegram_account,
        get_telegram_account,
        get_telegram_update_response,
        get_telegram_delivery_progress,
        save_telegram_delivery_progress,
        mark_telegram_update_ignored,
        save_telegram_update_response,
    )
    from wallet import get_wallet_balance
    from wallet_charges import get_charged_report

logger = logging.getLogger(__name__)
_CURRENT_UPDATE_ID: ContextVar[int | None] = ContextVar("telegram_update_id", default=None)


class TelegramConfigurationError(RuntimeError):
    pass


class TelegramRetryAfter(RuntimeError):
    def __init__(self, retry_after: int):
        self.retry_after = max(1, retry_after)
        super().__init__("Telegram rate limit exceeded")


def _api_call(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise TelegramConfigurationError("Telegram bot token is not configured")
    url = f"https://api.telegram.org/bot{token}/{method}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode("utf-8"))
            retry_after = int(payload.get("parameters", {}).get("retry_after", 1))
        except (ValueError, TypeError, AttributeError):
            retry_after = 1
        if error.code == 429:
            raise TelegramRetryAfter(retry_after) from error
        raise RuntimeError(f"Telegram API returned HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise RuntimeError(f"Telegram API request failed: {type(error).__name__}") from error
    if not isinstance(result, dict) or not result.get("ok"):
        parameters = result.get("parameters", {}) if isinstance(result, dict) else {}
        if isinstance(result, dict) and result.get("error_code") == 429:
            raise TelegramRetryAfter(int(parameters.get("retry_after", 1)))
        raise RuntimeError("Telegram API rejected the request")
    return result


def send_message(chat_id: int, text: str) -> None:
    # Persist the complete logical reply before delivery. A failed send must
    # never replace a successful report with a transport-error message.
    update_id = _CURRENT_UPDATE_ID.get()
    if update_id is not None:
        save_telegram_update_response(
            update_id=update_id,
            chat_id=chat_id,
            response_text=text,
        )
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [""]
    delivered = get_telegram_delivery_progress(update_id=update_id) if update_id is not None else 0
    for index in range(delivered, len(chunks)):
        attempts = 0
        while True:
            try:
                _api_call("sendMessage", {"chat_id": chat_id, "text": chunks[index]})
                break
            except TelegramRetryAfter as error:
                attempts += 1
                if attempts >= 5:
                    raise
                time.sleep(error.retry_after)
        if update_id is not None:
            save_telegram_delivery_progress(update_id=update_id, delivered_chunks=index + 1)
        if index + 1 < len(chunks):
            time.sleep(0.1)


def configure_webhook() -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    public_url = os.getenv("AUTOCHECK_PUBLIC_URL", "").strip().rstrip("/")
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not token:
        logger.info("Telegram bot is disabled: TELEGRAM_BOT_TOKEN is not set")
        return False
    if not public_url or not secret:
        logger.warning(
            "Telegram bot token is set but AUTOCHECK_PUBLIC_URL or TELEGRAM_WEBHOOK_SECRET is missing"
        )
        return False
    if not public_url.startswith("https://"):
        raise TelegramConfigurationError("AUTOCHECK_PUBLIC_URL must use HTTPS")
    allowed_secret_chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
    if len(secret) < 32 or not all(ch in allowed_secret_chars for ch in secret):
        raise TelegramConfigurationError(
            "TELEGRAM_WEBHOOK_SECRET must be at least 32 URL-safe ASCII characters"
        )
    _api_call(
        "setWebhook",
        {
            "url": f"{public_url}/telegram/webhook",
            "secret_token": secret,
            "allowed_updates": ["message"],
            "drop_pending_updates": False,
        },
    )
    logger.info("Telegram webhook configured")
    return True


def _telegram_client_request(user_id: int):
    """Build an internal request with a stable per-user address for abuse limits."""
    import ipaddress
    from starlette.requests import Request

    digest = hashlib.sha256(str(user_id).encode("ascii")).digest()
    address = ipaddress.IPv4Address(
        (10 << 24) | (digest[0] << 16) | (digest[1] << 8) | digest[2]
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/telegram/internal",
        "raw_path": b"/telegram/internal",
        "query_string": b"",
        "headers": [],
        "autocheck_channel": "telegram",
        "client": (str(address), 0),
        "server": ("localhost", 8000),
    }
    return Request(scope)


def _format_short(result: dict[str, Any]) -> str:
    lines = [
        "Краткая проверка AutoCheck",
        f"VIN: {result.get('vin') or 'не указан'}",
        f"Госномер: {result.get('plate') or 'не указан'}",
    ]
    precheck = result.get("precheck")
    if isinstance(precheck, dict):
        for key, value in list(precheck.items())[:12]:
            if value not in (None, "", [], {}):
                lines.append(f"{key}: {str(value)[:180]}")
    lines.append("Краткий отчёт бесплатный. Полный отчёт доступен после пополнения баланса.")
    return "\n".join(lines)


def _format_full(result: dict[str, Any]) -> str:
    """Render the normalized report without collapsing nested sections into one line."""
    lines = [
        "Полный отчёт AutoCheck получен.",
        f"VIN: {result.get('vin') or 'не указан'}",
        f"Госномер: {result.get('plate') or 'не указан'}",
        "Списана 1 проверка с баланса.",
    ]
    report = result.get("report")
    if not isinstance(report, dict):
        lines.append(json.dumps(result, ensure_ascii=False, default=str))
        return "\n".join(lines)

    vehicle = report.get("vehicle")
    if isinstance(vehicle, dict):
        lines.append("\nАвтомобиль:")
        for key, value in vehicle.items():
            if value not in (None, "", [], {}):
                lines.append(f"  {key}: {json.dumps(value, ensure_ascii=False, default=str)}")

    sections = report.get("sections")
    if isinstance(sections, dict):
        for section_name, section in sections.items():
            if not isinstance(section, dict):
                if section not in (None, "", [], {}):
                    lines.append(f"\n{section_name}: {json.dumps(section, ensure_ascii=False, default=str)}")
                continue
            status = section.get("status", "unknown")
            message = section.get("message", "")
            lines.append(f"\n{section_name}: {status}")
            if message:
                lines.append(f"  {message}")
            if section.get("source"):
                lines.append(f"  Источник: {section['source']}")
            data = section.get("data")
            if data not in (None, "", [], {}):
                rendered = json.dumps(data, ensure_ascii=False, default=str, indent=2)
                lines.append("  Данные:")
                lines.extend(f"    {line}" for line in rendered.splitlines())
    else:
        # Keep compatibility with older or provider-specific report shapes.
        for key, value in report.items():
            if key not in {"generated_at"} and value not in (None, "", [], {}):
                lines.append(f"\n{key}: {json.dumps(value, ensure_ascii=False, default=str, indent=2)}")
    if report.get("generated_at"):
        lines.append(f"\nДата формирования: {report['generated_at']}")
    provider_raw = result.get("provider_raw")
    if isinstance(provider_raw, dict):
        lines.append("\nДополнительные исходные данные поставщика:")
        rendered_raw = json.dumps(provider_raw, ensure_ascii=False, default=str, indent=2)
        lines.extend(f"  {line}" for line in rendered_raw.splitlines())
    return "\n".join(lines)

def _handle_message(message: dict[str, Any], update_id: int) -> None:
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    chat_id = chat.get("id")
    user_id = sender.get("id")
    text = message.get("text")
    if not isinstance(chat_id, int) or not isinstance(user_id, int) or not isinstance(text, str):
        return
    if chat.get("type") != "private":
        send_message(chat_id, "Для безопасности используйте AutoCheck в личном чате с ботом.")
        return

    command, _, argument = text.strip().partition(" ")
    command = command.split("@", 1)[0].lower()

    if command == "/help":
        send_message(
            chat_id,
            "Команды AutoCheck:\n"
            "/start — создать или открыть аккаунт\n"
            "/balance — баланс проверок\n"
            "/short VIN — бесплатный краткий отчёт\n"
            "/full VIN — полный отчёт за 1 проверку с баланса",
        )
        return

    if command == "/start":
        existing_account = get_telegram_account(telegram_user_id=user_id)
        if existing_account is None:
            try:
                from .main import enforce_rate_limit
            except ImportError:
                from main import enforce_rate_limit
            try:
                enforce_rate_limit(
                    _telegram_client_request(user_id),
                    action="register",
                    limit=5,
                    window_seconds=3600,
                )
            except Exception as error:
                detail = getattr(error, "detail", None) or "Слишком много попыток. Попробуйте позже."
                send_message(chat_id, str(detail)[:500])
                return
        account = get_or_create_telegram_account(
            telegram_user_id=user_id,
            username=sender.get("username"),
            first_name=sender.get("first_name"),
        )
        send_message(
            chat_id,
            "Добро пожаловать в AutoCheck! Аккаунт создан и привязан к вашему Telegram.\n\n"
            f"Ваш ID аккаунта: {account['account_id']}\n"
            "/balance — баланс проверок\n"
            "/short VIN — бесплатный краткий отчёт\n"
            "/full VIN — полный отчёт за 1 проверку с баланса\n"
            "/help — помощь",
        )
        return

    account = get_telegram_account(telegram_user_id=user_id)
    if account is None:
        send_message(chat_id, "Сначала отправьте /start для создания аккаунта AutoCheck.")
        return

    if command == "/balance":
        balance = get_wallet_balance(account_id=account["account_id"])
        send_message(
            chat_id,
            "Баланс AutoCheck:\n"
            f"Платные проверки: {balance['paid_checks']}\n"
            f"Подарочные проверки: {balance['gift_checks']}\n"
            f"Всего: {balance['total_checks']}",
        )
        return

    if command in {"/short", "/check"}:
        if not argument:
            send_message(chat_id, "Укажите VIN: /short XXXXXXXXXXXXXXXXX")
            return
        try:
            from .main import CarRequest, check_car
        except ImportError:
            from main import CarRequest, check_car
        try:
            car = CarRequest(vin=argument.strip().upper())
            request = _telegram_client_request(user_id)
            result = check_car(
                car=car,
                http_request=request,
                idempotency_key=f"tg:{user_id}:{update_id}",
            )
        except Exception as error:
            # A duplicate Telegram delivery can arrive while the original
            # short check is still running. Let the webhook return 503 so
            # Telegram retries later; never persist this transient 409 as
            # the update's final reply or advance delivery progress.
            if getattr(error, "status_code", None) in {409, 429}:
                # A concurrent duplicate or temporary rate limit is not the
                # final result for this update. Let Telegram retry it later.
                raise
            detail = getattr(error, "detail", None) or "Не удалось выполнить проверку."
            send_message(chat_id, f"Ошибка проверки: {str(detail)[:500]}")
            return
        send_message(chat_id, _format_short(result))
        return

    if command == "/full":
        if not argument:
            send_message(chat_id, "Укажите VIN: /full XXXXXXXXXXXXXXXXX")
            return
        try:
            from .main import CarRequest, check_car_full
        except ImportError:
            from main import CarRequest, check_car_full
        try:
            car = CarRequest(vin=argument.strip().upper())
            request = _telegram_client_request(user_id)
            result = check_car_full(
                car=car,
                http_request=request,
                account=account,
                idempotency_key=f"telegram:{user_id}:{update_id}",
                # Direct Python calls do not pass through FastAPI dependency
                # resolution; override Header's sentinel default explicitly.
                idempotency_key_header=None,
            )
        except Exception as error:
            # Temporary concurrency and quota responses must remain retryable;
            # persisting them would hide a report that may still complete.
            if getattr(error, "status_code", None) in {409, 429}:
                raise
            detail = getattr(error, "detail", None) or "Не удалось получить полный отчёт."
            send_message(chat_id, f"Ошибка полного отчёта: {str(detail)[:500]}")
            return
        send_message(chat_id, _format_full(result))
        return

    send_message(chat_id, "Неизвестная команда. Отправьте /help.")


def process_update(update: dict[str, Any]) -> None:
    update_id = update.get("update_id")
    if not isinstance(update_id, int) or update_id < 0:
        return
    if not claim_telegram_update(update_id=update_id):
        saved = get_telegram_update_response(update_id=update_id)
        if saved is None:
            # A process may have committed a full-report debit and its durable
            # report immediately before crashing, but not yet saved the Telegram
            # reply. Recover only when that exact purchase record exists; never
            # restart an uncharged/in-flight paid operation.
            message = update.get("message")
            text_value = message.get("text") if isinstance(message, dict) else None
            if isinstance(text_value, str):
                command = text_value.strip().partition(" ")[0].split("@", 1)[0].lower()
                sender = message.get("from") or {}
                user_id = sender.get("id")
                account = get_telegram_account(telegram_user_id=user_id) if isinstance(user_id, int) else None
                if command in {"/help", "/start", "/balance"}:
                    # These commands are read-only or idempotent account setup;
                    # they can safely be re-run if the process died before
                    # persisting their reply.
                    token = _CURRENT_UPDATE_ID.set(update_id)
                    try:
                        _handle_message(message, update_id)
                    finally:
                        _CURRENT_UPDATE_ID.reset(token)
                    return
                if command in {"/full", "/short", "/check"} and account is not None:
                    can_recover = False
                    if command == "/full":
                        # Re-entering with the same deterministic key is safe:
                        # check_car_full checks the durable wallet-attempt ledger
                        # before calling the provider. A prior charge replays its
                        # stored report; an in-flight/uncertain attempt is rejected;
                        # a request rejected before claiming (for example 429)
                        # can now proceed on Telegram's retry.
                        can_recover = True
                    else:
                        # Re-entering check_car with the same deterministic key
                        # returns its durable settled result; an uncertain or
                        # in-flight reservation is rejected without another call.
                        can_recover = True
                    if can_recover:
                        token = _CURRENT_UPDATE_ID.set(update_id)
                        try:
                            _handle_message(message, update_id)
                        finally:
                            _CURRENT_UPDATE_ID.reset(token)
                        return
            raise RuntimeError("Telegram update is already claimed but has no recoverable saved reply")
        if saved.get("ignored"):
            return
        token = _CURRENT_UPDATE_ID.set(update_id)
        try:
            send_message(saved["chat_id"], saved["response_text"])
        finally:
            _CURRENT_UPDATE_ID.reset(token)
        return

    token = _CURRENT_UPDATE_ID.set(update_id)
    try:
        message = update.get("message")
        if isinstance(message, dict):
            if not isinstance(message.get("text"), str):
                mark_telegram_update_ignored(update_id=update_id)
                return
            _handle_message(message, update_id)
    finally:
        _CURRENT_UPDATE_ID.reset(token)
