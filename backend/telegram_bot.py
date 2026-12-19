"""Telegram Bot API integration for AutoCheck.

The bot uses Telegram Stars (XTR) for in-bot digital report sales. All state is
stored in the same configured database as the AutoCheck wallet.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

try:
    from .wallet import (
        _connect, initialize_wallet_storage, get_wallet_balance,
    )
    from .providers import get_full_report_provider
    from .admin import get_admin_overview, list_telegram_users, grant_telegram_gift
    from .providers.base import ProviderError, ProviderNotConfigured
except ImportError:
    from wallet import (
        _connect, initialize_wallet_storage, get_wallet_balance,
    )
    from providers import get_full_report_provider
    from admin import get_admin_overview, list_telegram_users, grant_telegram_gift
    from providers.base import ProviderError, ProviderNotConfigured

VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
PLATE_PATTERN = re.compile(r"^[АВЕКМНОРСТУХABEKMHOPCTYX]\d{3}[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\d{2,3}$")
PLATE_TRANSLATION = str.maketrans({
    "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М",
    "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т",
    "Y": "У", "X": "Х",
})
MENU = {
    "keyboard": [
        [{"text": "📄 Полный отчёт"}],
        [{"text": "💳 Баланс"}, {"text": "📚 Мои отчёты"}],
        [{"text": "🆘 Поддержка"}],
    ],
    "resize_keyboard": True,
}
ADMIN_MENU = {
    "keyboard": [
        [{"text": "👥 Пользователи"}, {"text": "🎁 Начислить проверки"}],
        [{"text": "📊 Статистика"}, {"text": "⬅️ Главное меню"}],
    ],
    "resize_keyboard": True,
}
FULL_REPORT_PRICE_RUB = 180


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _token() -> str:
    return os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def _stars_price() -> int:
    raw = os.getenv("TELEGRAM_FULL_REPORT_PRICE_STARS", "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if 1 <= value <= 100000 else 0


def _telegram_admin_ids() -> set[str]:
    raw = os.getenv("TELEGRAM_ADMIN_IDS", os.getenv("TELEGRAM_ADMIN_ID", ""))
    return {value.strip() for value in raw.split(",") if value.strip().isdigit()}


def _is_telegram_admin(telegram_user_id: int) -> bool:
    return str(telegram_user_id) in _telegram_admin_ids()


def initialize_telegram_storage() -> None:
    initialize_wallet_storage()
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS telegram_updates (
                update_id INTEGER PRIMARY KEY,
                processed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_report_charges (
                telegram_charge_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL UNIQUE,
                account_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_refunds (
                telegram_charge_id TEXT PRIMARY KEY,
                status TEXT NOT NULL CHECK(status IN ('pending','refunded','failed')),
                updated_at TEXT NOT NULL,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS telegram_users (
                telegram_user_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL UNIQUE,
                chat_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_conversations (
                telegram_user_id TEXT PRIMARY KEY,
                pending_action TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_payment_intents (
                payload TEXT PRIMARY KEY,
                telegram_user_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                amount_stars INTEGER NOT NULL,
                currency TEXT NOT NULL CHECK(currency = 'XTR'),
                status TEXT NOT NULL CHECK(status IN ('pending','paid','failed')),
                created_at TEXT NOT NULL,
                paid_at TEXT,
                telegram_charge_id TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS telegram_report_jobs (
                order_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL UNIQUE,
                telegram_user_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                vehicle_input TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued','processing','sent','failed','refunded')),
                provider_report_id TEXT,
                pdf_url TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_telegram_jobs_status
                ON telegram_report_jobs(status, created_at);
            """
        )


def _telegram_call(method: str, payload: dict[str, Any], *, timeout: int = 20) -> dict[str, Any]:
    token = _token()
    if not token:
        raise RuntimeError("Telegram bot is not configured")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Telegram API request failed: {method}") from error
    if not isinstance(result, dict) or result.get("ok") is not True:
        description = result.get("description", "unknown Telegram API error") if isinstance(result, dict) else "invalid response"
        raise RuntimeError(f"Telegram API {method}: {description}")
    return result.get("result") or {}


def send_message(chat_id: str | int, text: str, *, reply_markup: dict[str, Any] | None = MENU) -> None:
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text[:4000],
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    _telegram_call("sendMessage", payload)


def _get_or_create_user(telegram_user_id: int, chat_id: int) -> str:
    initialize_telegram_storage()
    user_id = str(telegram_user_id)
    account_id = f"telegram:{user_id}"
    with _connect() as db:
        db.execute(
            """INSERT INTO telegram_users
               (telegram_user_id, account_id, chat_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(telegram_user_id) DO UPDATE SET
                 chat_id=excluded.chat_id, updated_at=excluded.updated_at""",
            (user_id, account_id, str(chat_id), _now(), _now()),
        )
    return account_id


def _set_pending_action(telegram_user_id: int, action: str | None) -> None:
    initialize_telegram_storage()
    with _connect() as db:
        db.execute(
            """INSERT INTO telegram_conversations (telegram_user_id, pending_action, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(telegram_user_id) DO UPDATE SET
                 pending_action=excluded.pending_action, updated_at=excluded.updated_at""",
            (str(telegram_user_id), action, _now()),
        )


def _get_pending_action(telegram_user_id: int) -> str | None:
    initialize_telegram_storage()
    with _connect() as db:
        row = db.execute(
            "SELECT pending_action FROM telegram_conversations WHERE telegram_user_id=?",
            (str(telegram_user_id),),
        ).fetchone()
    return row["pending_action"] if row else None


def _normalize_vehicle_input(value: str) -> tuple[str, str]:
    compact = re.sub(r"[\s-]", "", value.strip().upper())
    if VIN_PATTERN.fullmatch(compact):
        return "vin", compact
    plate = compact.translate(PLATE_TRANSLATION)
    if PLATE_PATTERN.fullmatch(plate):
        return "plate", plate
    raise ValueError("Не распознал данные. Отправьте VIN из 17 символов или госномер, например А123АА777.")


def _create_payment_intent(*, telegram_user_id: int, account_id: str, chat_id: int, amount_stars: int) -> str:
    payload = f"acfull:{uuid.uuid4().hex}"
    initialize_telegram_storage()
    with _connect() as db:
        db.execute(
            """INSERT INTO telegram_payment_intents
               (payload, telegram_user_id, account_id, chat_id, amount_stars, currency, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'XTR', 'pending', ?)""",
            (payload, str(telegram_user_id), account_id, str(chat_id), amount_stars, _now()),
        )
    return payload


def _send_full_invoice(*, telegram_user_id: int, account_id: str, chat_id: int, vehicle_input: str) -> None:
    amount = _stars_price()
    if amount <= 0:
        send_message(
            chat_id,
            "Оплата полного отчёта через Telegram пока не включена. Администратор должен задать TELEGRAM_FULL_REPORT_PRICE_STARS после проверки экономики Stars. Ничего не списано.",
        )
        return
    payload = _create_payment_intent(
        telegram_user_id=telegram_user_id,
        account_id=account_id,
        chat_id=chat_id,
        amount_stars=amount,
    )
    # Keep the requested vehicle in the signed, random invoice payload record.
    initialize_telegram_storage()
    with _connect() as db:
        db.execute(
            """INSERT INTO telegram_report_jobs
               (order_id, payload, telegram_user_id, account_id, chat_id, vehicle_input,
                status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)
               ON CONFLICT(payload) DO NOTHING""",
            (f"pending:{payload}", payload, str(telegram_user_id), account_id, str(chat_id), vehicle_input, _now(), _now()),
        )
    try:
        _telegram_call("sendInvoice", {
            "chat_id": chat_id,
            "title": "Полный отчёт AutoCheck",
            "description": f"Полная история автомобиля по VIN или госномеру. Цена на сайте: {FULL_REPORT_PRICE_RUB} ₽.",
            "payload": payload,
            "provider_token": "",
            "currency": "XTR",
            "prices": [{"label": "Полный отчёт", "amount": amount}],
        })
    except Exception:
        # Do not leave an orphaned pending order if Telegram rejects the invoice.
        with _connect() as db:
            db.execute("DELETE FROM telegram_report_jobs WHERE payload=? AND order_id=?", (payload, f"pending:{payload}"))
            db.execute("DELETE FROM telegram_payment_intents WHERE payload=? AND status='pending'", (payload,))
        raise


def _answer_pre_checkout(query: dict[str, Any]) -> None:
    query_id = query.get("id")
    from_user = query.get("from") or {}
    payload = query.get("invoice_payload")
    currency = query.get("currency")
    amount = query.get("total_amount")
    approved = False
    if query_id and isinstance(payload, str) and currency == "XTR" and isinstance(amount, int):
        initialize_telegram_storage()
        with _connect() as db:
            intent = db.execute(
                """SELECT i.telegram_user_id, i.amount_stars, i.status
                   FROM telegram_payment_intents i
                   JOIN telegram_report_jobs j ON j.payload=i.payload
                   WHERE i.payload=? AND j.order_id=?""",
                (payload, f"pending:{payload}"),
            ).fetchone()
        approved = bool(
            intent
            and intent["status"] == "pending"
            and intent["telegram_user_id"] == str(from_user.get("id"))
            and intent["amount_stars"] == amount
        )
    _telegram_call("answerPreCheckoutQuery", {
        "pre_checkout_query_id": query_id,
        "ok": approved,
        **({} if approved else {"error_message": "Счёт недействителен или устарел. Создайте новый заказ."}),
    })


def _record_report_charge(*, charge_id: str, order_id: str, account_id: str) -> bool:
    """Record a fulfilled Telegram Stars order once per Telegram charge ID."""
    initialize_telegram_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT order_id FROM telegram_report_charges WHERE telegram_charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing:
            db.commit()
            return existing["order_id"] == order_id
        db.execute(
            """INSERT INTO telegram_report_charges
               (telegram_charge_id, order_id, account_id, created_at)
               VALUES (?, ?, ?, ?)""",
            (charge_id, order_id, account_id, _now()),
        )
        db.commit()
    return True


def _handle_successful_payment(message: dict[str, Any], telegram_user_id: int, chat_id: int) -> None:
    payment = message.get("successful_payment") or {}
    payload = payment.get("invoice_payload")
    charge_id = payment.get("telegram_payment_charge_id")
    currency = payment.get("currency")
    amount = payment.get("total_amount")
    if not isinstance(payload, str) or not isinstance(charge_id, str) or not charge_id:
        send_message(chat_id, "Платёж получен, но данные заказа неполные. Напишите в поддержку.")
        return
    if currency != "XTR" or not isinstance(amount, int):
        send_message(chat_id, "Платёж получен с неподходящими параметрами. Напишите в поддержку.")
        return

    initialize_telegram_storage()
    outcome = "invalid"
    # Payment confirmation and queue promotion must be one transaction. If the
    # worker job cannot be promoted, leave the intent pending so Telegram's
    # webhook retry can safely finish the operation instead of losing a paid order.
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        intent = db.execute(
            "SELECT * FROM telegram_payment_intents WHERE payload=?",
            (payload,),
        ).fetchone()
        if intent and intent["status"] == "paid" and intent["telegram_charge_id"] == charge_id:
            db.commit()
            return
        if (
            intent
            and intent["status"] == "pending"
            and intent["telegram_user_id"] == str(telegram_user_id)
            and intent["currency"] == "XTR"
            and intent["amount_stars"] == amount
        ):
            updated_intent = db.execute(
                """UPDATE telegram_payment_intents
                   SET status='paid', paid_at=?, telegram_charge_id=?
                   WHERE payload=? AND status='pending'""",
                (_now(), charge_id, payload),
            )
            if updated_intent.rowcount == 1:
                queued = db.execute(
                    """UPDATE telegram_report_jobs SET order_id=?, status='queued', updated_at=?
                       WHERE payload=? AND order_id=?""",
                    (
                        f"tg-{hashlib.sha256(charge_id.encode()).hexdigest()[:24]}",
                        _now(),
                        payload,
                        f"pending:{payload}",
                    ),
                )
                if queued.rowcount == 1:
                    db.commit()
                    outcome = "confirmed"
                else:
                    db.rollback()
            else:
                db.rollback()

    if outcome == "confirmed":
        send_message(chat_id, "Оплата Stars подтверждена. Заказ создан, начинаю формировать полный отчёт. Это может занять несколько минут.")
    else:
        send_message(chat_id, "Платёж получен, но заказ не удалось автоматически подтвердить. Напишите в поддержку и укажите Telegram ID платежа из истории Stars.")


def _handle_text(message: dict[str, Any], account_id: str, telegram_user_id: int, chat_id: int) -> None:
    text = (message.get("text") or "").strip()

    if text in {"/id", "/myid"}:
        send_message(chat_id, f"Ваш Telegram ID: {telegram_user_id}")
        return

    if text.startswith("/admin"):
        if not _is_telegram_admin(telegram_user_id):
            send_message(chat_id, "Доступ запрещён.")
            return
        overview = get_admin_overview()
        send_message(
            chat_id,
            "🛠 Панель администратора AutoCheck\\n\\n"
            f"Пользователей: {overview.get('users_total', 0)}\\n"
            f"Покупных проверок на балансах: {overview.get('paid_checks_available', 0)}\\n"
            f"Подарочных проверок: {overview.get('gift_checks_available', 0)}\\n"
            f"Активных промокодов: {overview.get('active_promocodes', 0)}\\n"
            f"Операций по балансам: {overview.get('wallet_operations', 0)}\\n\\n"
            "Выберите действие:",
            reply_markup=ADMIN_MENU,
        )
        return

    if text == "👥 Пользователи" or text == "/users":
        if not _is_telegram_admin(telegram_user_id):
            send_message(chat_id, "Доступ запрещён.")
            return
        result = list_telegram_users(limit=20)
        if not result["items"]:
            send_message(chat_id, "Пользователей Telegram пока нет.", reply_markup=ADMIN_MENU)
            return
        lines = [f"👥 Пользователи Telegram: {result['total']} (последние {len(result['items'])})"]
        for user in result["items"]:
            total = user["paid_checks"] + user["gift_checks"]
            lines.append(
                f"ID: {user['telegram_user_id']} — всего {total} "
                f"(куплено {user['paid_checks']}, подарено {user['gift_checks']})"
            )
        send_message(chat_id, "\\n".join(lines), reply_markup=ADMIN_MENU)
        return

    if text == "🎁 Начислить проверки" or text == "/gift":
        if not _is_telegram_admin(telegram_user_id):
            send_message(chat_id, "Доступ запрещён.")
            return
        _set_pending_action(telegram_user_id, "admin_gift")
        send_message(
            chat_id,
            "🎁 Начисление подарочных проверок\\n"
            "Отправьте Telegram ID пользователя и количество через пробел.\\n"
            "Например: 123456789 1\\n\\n"
            "Пользователь должен предварительно запустить бота командой /start.",
            reply_markup=ADMIN_MENU,
        )
        return

    if text == "📊 Статистика":
        if not _is_telegram_admin(telegram_user_id):
            send_message(chat_id, "Доступ запрещён.")
            return
        overview = get_admin_overview()
        send_message(
            chat_id,
            "📊 Статистика AutoCheck\\n"
            f"Пользователей: {overview.get('users_total', 0)}\\n"
            f"Покупных проверок: {overview.get('paid_checks_available', 0)}\\n"
            f"Подарочных проверок: {overview.get('gift_checks_available', 0)}\\n"
            f"Промокодов: {overview.get('active_promocodes', 0)}\\n"
            f"Операций: {overview.get('wallet_operations', 0)}",
            reply_markup=ADMIN_MENU,
        )
        return

    if text == "⬅️ Главное меню":
        _set_pending_action(telegram_user_id, None)
        send_message(chat_id, "Главное меню AutoCheck.", reply_markup=MENU)
        return

    if text.startswith("/start"):
        send_message(
            chat_id,
            "Добро пожаловать в AutoCheck! Здесь доступен полный PDF-отчёт по истории автомобиля.",
            reply_markup=MENU,
        )
        return
    if text.startswith("/paysupport") or text == "🆘 Поддержка":
        send_message(
            chat_id,
            "Поддержка AutoCheck: опишите проблему и приложите Telegram ID платежа из истории Stars, если вопрос связан с оплатой. Возврат оплаты рассматривается по каждому заказу отдельно.",
        )
        return
    if text.startswith("/check") or text == "🔎 Краткая проверка":
        send_message(
            chat_id,
            "Краткие проверки отключены. В AutoCheck доступен только полный отчёт.",
            reply_markup=MENU,
        )
        return
    if text.startswith("/full") or text == "📄 Полный отчёт":
        _set_pending_action(telegram_user_id, "full")
        send_message(chat_id, "Отправьте VIN (17 символов) или госномер. После этого выставлю счёт в Telegram Stars.")
        return
    if text.startswith("/balance") or text == "💳 Баланс":
        balance = get_wallet_balance(account_id=account_id)
        send_message(
            chat_id,
            f"Баланс AutoCheck\nКупленные проверки: {balance['paid_checks']}\nПодарочные проверки: {balance['gift_checks']}\nВсего: {balance['total_checks']}",
        )
        return
    if text.startswith("/reports") or text == "📚 Мои отчёты":
        initialize_telegram_storage()
        with _connect() as db:
            rows = db.execute(
                """SELECT order_id, vehicle_input, status, created_at
                   FROM telegram_report_jobs WHERE telegram_user_id=?
                   ORDER BY created_at DESC LIMIT 10""",
                (str(telegram_user_id),),
            ).fetchall()
        if not rows:
            send_message(chat_id, "Пока заказов нет.")
        else:
            labels = {"queued": "в очереди", "processing": "формируется", "sent": "готов", "failed": "ошибка", "refunded": "возврат"}
            lines = ["Последние заказы:"]
            for row in rows:
                lines.append(f"{row['order_id']}: {row['vehicle_input']} — {labels.get(row['status'], row['status'])}")
            send_message(chat_id, "\n".join(lines))
        return

    action = _get_pending_action(telegram_user_id)
    if action == "admin_gift":
        if not _is_telegram_admin(telegram_user_id):
            _set_pending_action(telegram_user_id, None)
            send_message(chat_id, "Доступ запрещён.")
            return
        match = re.fullmatch(r"(\\d{1,20})\\s+([1-9]\\d{0,3}|10000)", text)
        if not match:
            send_message(chat_id, "Неверный формат. Отправьте: Telegram_ID количество (например, 123456789 1).")
            return
        try:
            result = grant_telegram_gift(
                telegram_user_id=match.group(1),
                amount=int(match.group(2)),
            )
        except ValueError as error:
            send_message(chat_id, str(error), reply_markup=ADMIN_MENU)
            return
        _set_pending_action(telegram_user_id, None)
        balance = result["balance"]
        send_message(
            chat_id,
            "✅ Проверки начислены\\n"
            f"Пользователь: {result['telegram_user_id']}\\n"
            f"Начислено: {result['gifted_checks']}\\n"
            f"Подарочный баланс: {balance['gift_checks']}\\n"
            f"Всего проверок: {balance['total_checks']}",
            reply_markup=ADMIN_MENU,
        )
        return
    if action != "full":
        send_message(chat_id, "Выберите полный отчёт в меню ниже.", reply_markup=MENU)
        return
    try:
        kind, value = _normalize_vehicle_input(text)
    except ValueError as error:
        send_message(chat_id, str(error))
        return
    _send_full_invoice(
        telegram_user_id=telegram_user_id,
        account_id=account_id,
        chat_id=chat_id,
        vehicle_input=f"{kind}:{value}",
    )
    _set_pending_action(telegram_user_id, None)


def handle_update(update: dict[str, Any]) -> None:
    if "pre_checkout_query" in update:
        _answer_pre_checkout(update["pre_checkout_query"])
        return
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    # Keep personal data and payment actions out of group chats.
    if chat.get("type") != "private" or not isinstance(sender.get("id"), int) or not isinstance(chat.get("id"), int):
        return
    telegram_user_id = sender["id"]
    chat_id = chat["id"]
    account_id = _get_or_create_user(telegram_user_id, chat_id)
    if "successful_payment" in message:
        _handle_successful_payment(message, telegram_user_id, chat_id)
        return
    _handle_text(message, account_id, telegram_user_id, chat_id)


def validate_webhook_secret(received: str | None) -> bool:
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    return bool(expected and received and hmac.compare_digest(expected, received))


def process_next_report_job() -> bool:
    """Process one queued paid report; intended for a separate worker process."""
    initialize_telegram_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        # Recover jobs abandoned by a crashed worker after 15 minutes.
        db.execute(
            """UPDATE telegram_report_jobs SET status='queued', updated_at=?
               WHERE status='processing' AND updated_at < ?""",
            (_now(), datetime.fromtimestamp(time.time() - 900, timezone.utc).isoformat()),
        )
        refund_job = db.execute(
            """SELECT * FROM telegram_report_jobs
               WHERE status='failed' AND error LIKE '%refund pending:%'
               ORDER BY updated_at LIMIT 1"""
        ).fetchone()
        if refund_job:
            db.execute(
                "UPDATE telegram_report_jobs SET status='processing', updated_at=? WHERE order_id=?",
                (_now(), refund_job["order_id"]),
            )
            db.commit()
            try:
                _refund_paid_order(refund_job)
                with _connect() as refund_db:
                    refund_db.execute(
                        "UPDATE telegram_report_jobs SET status='refunded', updated_at=? WHERE order_id=?",
                        (_now(), refund_job["order_id"]),
                    )
                send_message(refund_job["chat_id"], "Возврат Stars по вашему заказу выполнен.")
            except Exception as refund_error:
                with _connect() as refund_db:
                    refund_db.execute(
                        "UPDATE telegram_report_jobs SET status='failed', error=?, updated_at=? WHERE order_id=?",
                        (f"refund pending: {str(refund_error)[:350]}", _now(), refund_job["order_id"]),
                    )
            return True

        job = db.execute(
            "SELECT * FROM telegram_report_jobs WHERE status='queued' AND order_id NOT LIKE 'pending:%' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if not job:
            db.commit()
            return False
        db.execute(
            "UPDATE telegram_report_jobs SET status='processing', updated_at=? WHERE order_id=? AND status='queued'",
            (_now(), job["order_id"]),
        )
        db.commit()

    try:
        kind, value = job["vehicle_input"].split(":", 1)
        provider = get_full_report_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник полного отчёта не настроен")
        report = provider.get_report(vin=value if kind == "vin" else None, plate=value if kind == "plate" else None)
        pdf_url = report.get("pdf_url")
        if getattr(provider, "name", "") == "antiperekup":
            if not isinstance(pdf_url, str) or not pdf_url.startswith("https://"):
                raise ProviderError("Поставщик не вернул PDF полного отчёта")
        else:
            raise ProviderError("Telegram-бот пока принимает только PDF-отчёты Антиперекуп")
        _telegram_call("sendDocument", {
            "chat_id": job["chat_id"],
            "document": pdf_url,
            "caption": f"Полный отчёт AutoCheck готов. Заказ {job['order_id']}.",
        }, timeout=30)
        with _connect() as db:
            intent = db.execute(
                "SELECT telegram_charge_id FROM telegram_payment_intents WHERE payload=?",
                (job["payload"],),
            ).fetchone()
        if not intent or not intent["telegram_charge_id"]:
            raise RuntimeError("Telegram payment charge ID is missing")
        if not _record_report_charge(
            charge_id=intent["telegram_charge_id"],
            order_id=job["order_id"],
            account_id=job["account_id"],
        ):
            raise RuntimeError("Telegram charge ID was already used by another order")
        with _connect() as db:
            db.execute(
                """UPDATE telegram_report_jobs SET status='sent', provider_report_id=?, pdf_url=?, updated_at=?
                   WHERE order_id=?""",
                (report.get("request_id"), pdf_url, _now(), job["order_id"]),
            )
    except Exception as error:
        try:
            _refund_paid_order(job)
        except Exception as refund_error:
            with _connect() as db:
                db.execute(
                    "UPDATE telegram_report_jobs SET status='failed', error=?, updated_at=? WHERE order_id=?",
                    (f"{str(error)[:250]}; refund pending: {str(refund_error)[:200]}", _now(), job["order_id"]),
                )
            send_message(job["chat_id"], "Не удалось завершить отчёт. Возврат Stars ожидает обработки поддержки; повторно оплачивать заказ не нужно.")
            return True
        with _connect() as db:
            db.execute(
                "UPDATE telegram_report_jobs SET status='refunded', error=?, updated_at=? WHERE order_id=?",
                (str(error)[:500], _now(), job["order_id"]),
            )
        send_message(job["chat_id"], "Не удалось сформировать PDF. Оплата Stars возвращена.")
        return True
    return True


def _refund_paid_order(job: Any) -> None:
    initialize_telegram_storage()
    with _connect() as db:
        intent = db.execute(
            "SELECT telegram_user_id, telegram_charge_id FROM telegram_payment_intents WHERE payload=?",
            (job["payload"],),
        ).fetchone()
    if not intent or not intent["telegram_charge_id"]:
        raise RuntimeError("Telegram charge ID not found for refund")
    charge_id = intent["telegram_charge_id"]
    with _connect() as db:
        refund = db.execute(
            "SELECT status FROM telegram_refunds WHERE telegram_charge_id=?",
            (charge_id,),
        ).fetchone()
        if refund and refund["status"] == "refunded":
            return
        db.execute(
            """INSERT INTO telegram_refunds (telegram_charge_id, status, updated_at)
               VALUES (?, 'pending', ?)
               ON CONFLICT(telegram_charge_id) DO UPDATE SET status='pending', updated_at=excluded.updated_at""",
            (charge_id, _now()),
        )
    try:
        _telegram_call("refundStarPayment", {
            "user_id": int(intent["telegram_user_id"]),
            "telegram_payment_charge_id": charge_id,
        })
    except RuntimeError as error:
        # A retry after a process crash may encounter an already completed refund.
        if "already refunded" not in str(error).lower() and "already been refunded" not in str(error).lower():
            raise
    with _connect() as db:
        db.execute(
            "UPDATE telegram_refunds SET status='refunded', updated_at=?, error=NULL WHERE telegram_charge_id=?",
            (_now(), charge_id),
        )


def process_telegram_update(update: dict[str, Any]) -> bool:
    """Deduplicate Telegram webhook retries while allowing failed updates to retry."""
    update_id = update.get("update_id")
    if not isinstance(update_id, int):
        raise ValueError("Telegram update_id is required")
    initialize_telegram_storage()
    with _connect() as db:
        # Distinguish a genuine duplicate from a database outage. Swallowing all
        # insert errors would make the webhook return HTTP 200 and permanently
        # lose payment updates while PostgreSQL is unavailable.
        claimed = db.execute(
            """INSERT INTO telegram_updates (update_id, processed_at)
               VALUES (?, ?)
               ON CONFLICT(update_id) DO NOTHING
               RETURNING update_id""",
            (update_id, _now()),
        ).fetchone()
        if claimed is None:
            return False
    try:
        handle_update(update)
    except Exception:
        with _connect() as db:
            db.execute("DELETE FROM telegram_updates WHERE update_id=?", (update_id,))
        raise
    return True
