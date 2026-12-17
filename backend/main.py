import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime


from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, field_validator, model_validator

try:
    from .abuse_controls import (
        AbuseControlStorageError,
        ProviderBudgetExceeded,
        ProviderRequestConflict,
        ProviderRequestInProgress,
        ProviderRequestUncertain,
        RateLimitExceeded,
        check_rate_limit,
        check_rate_limit_available,
        ensure_request_not_in_progress,
        client_address,
        client_network_key,
        configured_budget,
        ensure_provider_budget_available,
        get_provider_result,
        provider_price_to_minor,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from .report import build_empty_report, normalize_apipoint_report
    from .providers import get_provider, get_provider_status
    from .providers.base import ProviderError, ProviderNotConfigured
    from .wallet_charges import claim_full_report_attempt, complete_full_report_attempt, consume_check, get_charged_report
    from .vin_decoder import decode_vin_with_nhtsa
    from .auth import (
        is_admin_account,
        login_account,
        register_account,
        resolve_session,
        revoke_session,
    )
    from .wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from .admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo
    from .telegram_bot import configure_webhook, process_update
except ImportError:
    # Also supports running Uvicorn from inside the backend folder.
    from abuse_controls import (
        AbuseControlStorageError,
        ProviderBudgetExceeded,
        ProviderRequestConflict,
        ProviderRequestInProgress,
        ProviderRequestUncertain,
        RateLimitExceeded,
        check_rate_limit,
        check_rate_limit_available,
        ensure_request_not_in_progress,
        client_address,
        client_network_key,
        configured_budget,
        ensure_provider_budget_available,
        get_provider_result,
        provider_price_to_minor,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from report import build_empty_report, normalize_apipoint_report
    from providers import get_provider, get_provider_status
    from providers.base import ProviderError, ProviderNotConfigured
    from wallet_charges import claim_full_report_attempt, complete_full_report_attempt, consume_check, get_charged_report
    from vin_decoder import decode_vin_with_nhtsa
    from auth import (
        is_admin_account,
        login_account,
        register_account,
        resolve_session,
        revoke_session,
    )
    from wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo
    from telegram_bot import configure_webhook, process_update

app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.5.0",
)
logger = logging.getLogger(__name__)

# For production set AUTOCHECK_ALLOWED_ORIGINS to a comma-separated
# allowlist of trusted web origins. The wildcard default is for local development.
_allowed_origins = [
    origin.strip()
    for origin in os.getenv("AUTOCHECK_ALLOWED_ORIGINS", "*").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)

bearer_scheme = HTTPBearer(auto_error=False)


def enforce_rate_limit(request: Request, *, action: str, limit: int, window_seconds: int) -> None:
    try:
        address = client_address(request)
        check_rate_limit(
            action=action,
            client_ip=client_network_key(address),
            limit=limit,
            window_seconds=window_seconds,
        )
    except RateLimitExceeded as error:
        raise HTTPException(
            status_code=429,
            detail="Слишком много попыток. Попробуйте позже.",
            headers={"Retry-After": str(max(1, error.retry_after))},
        ) from error
    except AbuseControlStorageError as error:
        raise HTTPException(
            status_code=503,
            detail="Защита запросов временно недоступна; повторите позже",
        ) from error

# Russian registration plates use only these letters.
PLATE_LETTERS = "АВЕКМНОРСТУХABEKMHOPCTYX"
PLATE_PATTERN = re.compile(
    rf"[{PLATE_LETTERS}]\d{{3}}[{PLATE_LETTERS}]{{2}}\d{{2,3}}"
)
VIN_PATTERN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")


class AccountRequest(BaseModel):
    email: str
    password: str

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return str(value).strip().lower()

    @field_validator("password", mode="before")
    @classmethod
    def keep_password_exact(cls, value):
        return str(value)


class PromoRequest(BaseModel):
    code: str


class AdminWalletAdjustment(BaseModel):
    email: str
    bucket: str = "gift_checks"
    delta: int
    reason: str


class AdminPromoRequest(BaseModel):
    code: str
    gift_checks: int
    max_activations: int | None = None
    expires_at: str | None = None
    label: str | None = None


class CarRequest(BaseModel):
    vin: str | None = None
    plate: str | None = None

    @field_validator("vin", "plate", mode="before")
    @classmethod
    def normalize_values(cls, value):
        if value is None:
            return None
        return str(value).strip().upper()

    @field_validator("plate")
    @classmethod
    def normalize_plate(cls, value):
        if value is None:
            return None
        return re.sub(r"[\s-]", "", value)

    @model_validator(mode="after")
    def check_car_data(self):
        if not self.vin and not self.plate:
            raise ValueError("Укажите VIN или госномер автомобиля")
        if self.vin and not VIN_PATTERN.fullmatch(self.vin):
            raise ValueError("VIN должен содержать 17 символов и не содержать I, O или Q")
        if self.plate and not PLATE_PATTERN.fullmatch(self.plate):
            raise ValueError("Неверный формат госномера. Пример: А123АА777")
        return self


def current_account(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
):
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется войти в аккаунт",
            headers={"WWW-Authenticate": "Bearer"},
        )
    account = resolve_session(credentials.credentials)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сессия истекла. Войдите снова",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return account


def require_admin(account=Depends(current_account)):
    if not is_admin_account(account):
        raise HTTPException(status_code=403, detail="Доступ только для администратора")
    return account


@app.get("/")
def home():
    return {"status": "online", "project": "AutoCheck", "api_version": app.version}


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.on_event("startup")
async def configure_telegram_webhook_on_startup():
    """Register Telegram's webhook when all required secrets are configured."""
    try:
        await asyncio.to_thread(configure_webhook)
    except Exception:
        logger.exception("Telegram webhook configuration failed; API startup continues")


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    """Receive authenticated Telegram updates."""
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not secret or not x_telegram_bot_api_secret_token or not hmac.compare_digest(
        secret, x_telegram_bot_api_secret_token
    ):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret")
    # Operator kill switch: disable all Telegram command processing without
    # relying on token removal or webhook deletion.
    if os.getenv("AUTOCHECK_TELEGRAM_ENABLED", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        raise HTTPException(status_code=503, detail="Telegram bot is temporarily disabled")
    # Removing the bot token must also stop command execution: an old webhook
    # can remain registered at Telegram after credentials are revoked.
    if not os.getenv("TELEGRAM_BOT_TOKEN", "").strip():
        raise HTTPException(status_code=503, detail="Telegram bot credentials are not configured")
    max_body_size = 1024 * 1024
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Invalid Content-Length") from error
        if declared_size < 0:
            raise HTTPException(status_code=400, detail="Invalid Content-Length")
        if declared_size > max_body_size:
            raise HTTPException(status_code=413, detail="Telegram update is too large")

    body_chunks = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > max_body_size:
            raise HTTPException(status_code=413, detail="Telegram update is too large")
        body_chunks.append(chunk)
    body = b"".join(body_chunks)
    try:
        update = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=400, detail="Invalid Telegram update") from error
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Invalid Telegram update")
    try:
        await asyncio.to_thread(process_update, update)
    except Exception as error:
        # The update is claimed before any paid operation. A saved reply is
        # replayed on Telegram retries; an unsaved pending update never repeats
        # the provider call or wallet debit.
        logger.exception("Telegram update processing failed")
        raise HTTPException(
            status_code=503,
            detail="Telegram update processing failed; a safe retry may redeliver the saved reply",
        ) from error
    return {"ok": True}


@app.post("/auth/register")
def register(request: AccountRequest, http_request: Request):
    enforce_rate_limit(http_request, action="register", limit=5, window_seconds=3600)
    try:
        return register_account(email=request.email, password=request.password)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/auth/login")
def login(request: AccountRequest, http_request: Request):
    enforce_rate_limit(http_request, action="login", limit=8, window_seconds=900)
    try:
        return login_account(email=request.email, password=request.password)
    except ValueError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error


@app.get("/auth/me")
def me(account=Depends(current_account)):
    return {
        "account_id": account["account_id"],
        "email": account["email"],
        "is_admin": is_admin_account(account),
        "balance": get_wallet_balance(account_id=account["account_id"]),
    }


@app.post("/auth/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    account=Depends(current_account),
):
    revoke_session(credentials.credentials)
    return {"success": True, "message": "Вы вышли из аккаунта"}


@app.post("/promo/redeem")
def redeem_promo(request: PromoRequest, http_request: Request, account=Depends(current_account)):
    enforce_rate_limit(http_request, action="promo", limit=10, window_seconds=900)
    try:
        return redeem_promo_code(account_id=account["account_id"], code=request.code)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/wallet/history")
def wallet_history(account=Depends(current_account)):
    return {"items": get_wallet_ledger(account_id=account["account_id"])}


@app.get("/admin/overview")
def admin_overview(admin=Depends(require_admin)):
    return get_admin_overview()


@app.get("/admin/users")
def admin_users(limit: int = 100, offset: int = 0, admin=Depends(require_admin)):
    return list_users(limit=limit, offset=offset)


@app.post("/admin/wallet/adjust")
def admin_wallet_adjustment(request: AdminWalletAdjustment, admin=Depends(require_admin)):
    try:
        return adjust_user_wallet(
            email=request.email,
            bucket=request.bucket,
            delta=request.delta,
            reason=request.reason,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/admin/promocodes")
def admin_promocode_create(request: AdminPromoRequest, admin=Depends(require_admin)):
    try:
        expiry = datetime.fromisoformat(request.expires_at) if request.expires_at else None
        return admin_create_promo(
            code=request.code,
            gift_checks=request.gift_checks,
            max_activations=request.max_activations,
            expires_at=expiry,
            label=request.label,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error



@app.get("/integrations/status")
def integrations_status():
    """Expose vehicle-data provider readiness without exposing credentials."""
    return {"vehicle_data": get_provider_status()}

@app.post("/check-car")
def check_car(
    car: CarRequest,
    http_request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Free-to-user preliminary report guarded by durable provider-spend controls."""

    key = idempotency_key or str(uuid.uuid4())
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
        raise HTTPException(status_code=400, detail="Некорректный Idempotency-Key")
    channel = "telegram" if http_request.scope.get("autocheck_channel") == "telegram" else "http"
    # Preserve the original HTTP idempotency namespace so deployments do not
    # lose cached results or uncertain reservations created before Telegram.
    request_identity = f"telegram\x00{key}" if channel == "telegram" else key
    request_id = hashlib.sha256(request_identity.encode("utf-8")).hexdigest()
    request_payload = json.dumps(
        {"vin": car.vin, "plate": car.plate},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    request_hash = hashlib.sha256(request_payload.encode("utf-8")).hexdigest()
    try:
        cached_result = get_provider_result(
            request_id=request_id,
            request_hash=request_hash,
        )
    except ProviderRequestConflict as error:
        raise HTTPException(
            status_code=409,
            detail="Этот Idempotency-Key уже использован для другого автомобиля",
        ) from error
    except AbuseControlStorageError as error:
        raise HTTPException(
            status_code=503,
            detail="Хранилище результатов временно недоступно; запрос к поставщику заблокирован",
        ) from error
    if cached_result is not None:
        # Replays are cheap for the provider, but still count toward public read throttling.
        enforce_rate_limit(http_request, action="short_report", limit=10, window_seconds=300)
        return cached_result

    if car.vin and not VIN_PATTERN.fullmatch(car.vin):
        raise HTTPException(status_code=400, detail="Некорректный VIN")
    if car.plate and not PLATE_PATTERN.fullmatch(car.plate):
        raise HTTPException(status_code=400, detail="Некорректный госномер")

    try:
        ensure_request_not_in_progress(request_id=request_id, request_hash=request_hash)
    except ProviderRequestConflict as error:
        raise HTTPException(status_code=409, detail="Этот Idempotency-Key уже использован для другого автомобиля") from error
    except ProviderRequestUncertain as error:
        raise HTTPException(
            status_code=424,
            detail=(
                "Попытка проверки завершилась без сохранённого результата. Поставщик мог "
                "обработать запрос, поэтому резерв сохранён и повторный платный вызов заблокирован. "
                "Не начинайте новую проверку с другим ключом до сверки списания."
            ),
            headers={"X-AutoCheck-Request-State": "uncertain"},
        ) from error
    except ProviderRequestInProgress as error:
        raise HTTPException(
            status_code=409,
            detail="Запрос с этим Idempotency-Key уже выполняется или требует сверки; повторите с тем же ключом",
            headers={"Retry-After": "2"},
        ) from error
    except AbuseControlStorageError as error:
        raise HTTPException(status_code=503, detail="Состояние предыдущего запроса временно недоступно") from error

    try:
        provider = get_provider()
        if provider is None or not hasattr(provider, "get_precheck"):
            raise ProviderNotConfigured("Источник предварительной проверки не настроен")
        provider_status = provider.status()
        if not provider_status.get("ready"):
            raise ProviderNotConfigured("Источник предварительной проверки не настроен")
        validator = getattr(provider, "validate_precheck_input", None)
        if callable(validator):
            validator(vin=car.vin, plate=car.plate)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderNotConfigured as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except AbuseControlStorageError as error:
        raise HTTPException(status_code=503, detail="Настройки защиты временно недоступны") from error

    try:
        address = client_address(http_request)
        check_rate_limit_available(
            action="short_report",
            client_ip=client_network_key(address),
            limit=10,
            window_seconds=300,
        )
        estimated_cost, daily_cap, total_cap = configured_budget()
        ensure_provider_budget_available(
            amount_minor=estimated_cost,
            daily_cap_minor=daily_cap,
            total_cap_minor=total_cap,
        )
    except RateLimitExceeded as error:
        raise HTTPException(
            status_code=429,
            detail="Слишком много попыток. Попробуйте позже.",
            headers={"Retry-After": str(max(1, error.retry_after))},
        ) from error
    except ProviderBudgetExceeded as error:
        raise HTTPException(status_code=429, detail="Лимит расходов на запросы к поставщику исчерпан; попробуйте позже") from error
    except AbuseControlStorageError as error:
        raise HTTPException(status_code=503, detail="Лимит расходов временно недоступен; запрос к поставщику заблокирован") from error

    enforce_rate_limit(http_request, action="short_report", limit=10, window_seconds=300)

    try:
        reservation = reserve_provider_spend(
            request_id=request_id,
            amount_minor=estimated_cost,
            daily_cap_minor=daily_cap,
            total_cap_minor=total_cap,
            request_hash=request_hash,
        )
    except ProviderRequestConflict as error:
        raise HTTPException(
            status_code=409,
            detail="Этот Idempotency-Key уже использован для другого автомобиля",
        ) from error
    except ProviderRequestUncertain as error:
        raise HTTPException(
            status_code=424,
            detail=(
                "Попытка проверки завершилась без сохранённого результата. Поставщик мог "
                "обработать запрос, поэтому резерв сохранён и повторный платный вызов заблокирован. "
                "Не начинайте новую проверку с другим ключом до сверки списания."
            ),
            headers={"X-AutoCheck-Request-State": "uncertain"},
        ) from error
    except ProviderRequestInProgress as error:
        raise HTTPException(
            status_code=409,
            detail="Запрос с этим Idempotency-Key уже выполняется или завершился без сохранённого результата",
            headers={"Retry-After": "2"},
        ) from error
    except ProviderBudgetExceeded as error:
        raise HTTPException(
            status_code=429,
            detail="Лимит расходов на запросы к поставщику исчерпан; попробуйте позже",
        ) from error
    except AbuseControlStorageError as error:
        raise HTTPException(
            status_code=503,
            detail="Лимит расходов временно недоступен; запрос к поставщику заблокирован",
        ) from error
    if reservation["status"] == "completed":
        return reservation["response"]

    try:
        precheck = provider.get_precheck(vin=car.vin, plate=car.plate)
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="Не удалось получить краткий отчёт от поставщика данных",
        ) from error

    vin = precheck.get("vin") or car.vin
    try:
        vin_result = decode_vin_with_nhtsa(vin) if vin else None
    except Exception:
        logger.warning("VIN decoding failed for a short report", exc_info=True)
        vin_result = None
    vehicle = (
        vin_result.get("data")
        if vin_result and vin_result.get("data")
        else None
    )
    response = {
        "status": "short",
        "vin": vin,
        "plate": precheck.get("plate") or car.plate,
        "provider": precheck.get("provider"),
        "provider_price_rub": precheck.get("price"),
        "precheck": precheck.get("data"),
        "report": build_empty_report(vehicle=vehicle, vin_decode=vin_result),
        "message": "Предварительная проверка ApiPoint выполнена. Для полной истории закажите полный отчёт.",
    }
    try:
        saved = settle_provider_spend(
            request_id=request_id,
            request_hash=request_hash,
            actual_amount_minor=provider_price_to_minor(precheck.get("price")),
            response=response,
        )
    except AbuseControlStorageError as error:
        raise HTTPException(
            status_code=503,
            detail=(
                "Не удалось надёжно сохранить результат. Повтор с тем же "
                "Idempotency-Key не вызовет поставщика повторно."
            ),
        ) from error
    return saved["response"]

@app.post("/check-car/full")
def check_car_full(
    car: CarRequest,
    http_request: Request,
    account=Depends(current_account),
    idempotency_key: str | None = None,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Paid full report: call the provider only for an account with a check,
    and debit exactly one check only after a non-empty provider report arrives.
    """
    if idempotency_key and idempotency_key_header and idempotency_key != idempotency_key_header:
        raise HTTPException(status_code=400, detail="Заголовок и параметр Idempotency-Key не совпадают")
    charge_key = idempotency_key_header or idempotency_key or str(uuid.uuid4())
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", charge_key):
        raise HTTPException(status_code=400, detail="Некорректный Idempotency-Key")
    request_fingerprint = hashlib.sha256(
        json.dumps(
            {"vin": car.vin, "plate": car.plate},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    # Cached full-report reads are still authenticated data access and must
    # consume the same per-account request quota as fresh provider operations.
    enforce_rate_limit(http_request, action="full_report", limit=3, window_seconds=300)

    if idempotency_key_header or idempotency_key:
        previous_purchase = get_charged_report(
            account_id=account["account_id"],
            idempotency_key=charge_key,
            request_fingerprint=request_fingerprint,
        )
        if previous_purchase is not None:
            if previous_purchase.get("idempotency_conflict"):
                raise HTTPException(
                    status_code=409,
                    detail="Этот Idempotency-Key уже использован для другого автомобиля",
                )
            if previous_purchase["report_payload"] is None:
                raise HTTPException(
                    status_code=424,
                    detail="Списание уже зафиксировано, но отчёт требует сверки; повторное списание заблокировано",
                    headers={"X-AutoCheck-Request-State": "uncertain"},
                )
            current_balance = get_wallet_balance(account_id=account["account_id"])
            return {**previous_purchase["report_payload"], "wallet": current_balance}

    balance = get_wallet_balance(account_id=account["account_id"])
    if balance["total_checks"] < 1:
        raise HTTPException(
            status_code=402,
            detail="Недостаточно проверок на балансе для полного отчёта",
        )

    # Validate provider readiness and input before persisting a claim. A
    # missing API key/provider must not leave a paid attempt permanently locked.
    try:
        provider = get_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник автомобильных данных не выбран")
        provider_status = provider.status()
        if not provider_status.get("ready"):
            raise ProviderNotConfigured("Источник автомобильных данных не настроен")
        validator = getattr(provider, "validate_precheck_input", None)
        if callable(validator):
            validator(vin=car.vin, plate=car.plate)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderNotConfigured as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    try:
        attempt_state = claim_full_report_attempt(
            account_id=account["account_id"],
            idempotency_key=charge_key,
            request_fingerprint=request_fingerprint,
        )
    except Exception as error:
        logger.exception("Could not claim full-report provider attempt")
        raise HTTPException(
            status_code=503,
            detail="Не удалось безопасно зарезервировать запрос; поставщик не вызывался",
        ) from error
    if attempt_state == "conflict":
        raise HTTPException(
            status_code=409,
            detail="Этот Idempotency-Key уже использован для другого автомобиля",
        )
    if attempt_state == "in_progress":
        raise HTTPException(
            status_code=409,
            detail="Для этого аккаунта уже выполняется полный отчёт; повторите позже с тем же ключом",
            headers={"Retry-After": "2"},
        )
    if attempt_state == "insufficient_balance":
        raise HTTPException(
            status_code=402,
            detail="Недостаточно проверок на балансе для полного отчёта",
        )
    if attempt_state == "uncertain":
        raise HTTPException(
            status_code=424,
            detail="Предыдущая попытка могла быть оплачена поставщику; повторный вызов заблокирован, требуется сверка",
            headers={"X-AutoCheck-Request-State": "uncertain"},
        )

    try:
        provider_result = provider.get_report(vin=car.vin, plate=car.plate)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="Не удалось получить полный отчёт от поставщика данных",
        ) from error

    report_data = provider_result.get("report") if isinstance(provider_result, dict) else None
    metadata_keys = {
        "Task", "Msg", "StartRequest", "CompleteRequest", "Error", "RequestParams"
    }
    meaningful_report = (
        {key: value for key, value in report_data.items() if key not in metadata_keys}
        if isinstance(report_data, dict)
        else {}
    )
    if not meaningful_report or not any(
        value not in (None, "", [], {}) for value in meaningful_report.values()
    ):
        raise HTTPException(
            status_code=502,
            detail="Поставщик не вернул содержательные данные отчёта; проверка не списана",
        )

    normalized_report = normalize_apipoint_report(
        report_data,
        vin=provider_result.get("vin") or car.vin,
        plate=provider_result.get("plate") or car.plate,
    )
    report_payload = {
        "status": "full",
        "vin": provider_result.get("vin") or car.vin,
        "plate": provider_result.get("plate") or car.plate,
        "provider": provider_result.get("provider"),
        "provider_price_rub": provider_result.get("price"),
        "report": normalized_report,
        "provider_raw": report_data,
        "message": "Полный отчёт получен. Неопознанные поля сохранены в исходных данных поставщика.",
    }
    try:
        charge = consume_check(
            account_id=account["account_id"],
            idempotency_key=charge_key,
            report_payload=report_payload,
            request_fingerprint=request_fingerprint,
        )
    except ValueError as error:
        raise HTTPException(status_code=402, detail=str(error)) from error
    if charge.get("idempotency_conflict"):
        raise HTTPException(
            status_code=409,
            detail="Этот Idempotency-Key уже использован для другого автомобиля",
        )
    complete_full_report_attempt(
        account_id=account["account_id"],
        idempotency_key=charge_key,
    )
    if charge.get("report_payload") is None:
        raise HTTPException(
            status_code=424,
            detail="Списание уже зафиксировано, но сохранённый отчёт недоступен; повторное списание заблокировано",
            headers={"X-AutoCheck-Request-State": "uncertain"},
        )
    return {**charge["report_payload"], "wallet": charge["balance"]}
