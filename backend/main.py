import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime
from html import escape as xml_escape
from urllib.parse import parse_qs


from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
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
        short_report_request_hash,
        provider_price_to_minor,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from .report import (
        build_empty_report,
        has_meaningful_report_data,
        normalize_apipoint_report,
    )
    from .report_idempotency import (
        claim_report_request,
        complete_report_request,
        fail_report_request,
        validate_idempotency_key,
        report_request_hash,
        prepare_report_idempotency_key,
        InsufficientWalletBalanceError,
        acknowledge_report_idempotency_key,
        release_report_request,
    )
    from .providers import get_provider, get_full_report_provider, get_provider_status
    from .providers.base import ProviderError, ProviderNotConfigured
    from .wallet_charges import consume_check, reserve_check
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

    from .payanyway import (
        PayAnyWayConfig, PayAnyWayError, create_payment_url,
        verify_check_request, verify_pay_notification, response_signature,
    )
    from .payment_orders import (
        create_payment_order, get_payment_order, settle_payment_order,
    )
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
        short_report_request_hash,
        provider_price_to_minor,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from report import (
        build_empty_report,
        has_meaningful_report_data,
        normalize_apipoint_report,
    )
    from report_idempotency import (
        claim_report_request,
        complete_report_request,
        fail_report_request,
        validate_idempotency_key,
        report_request_hash,
        prepare_report_idempotency_key,
        InsufficientWalletBalanceError,
        acknowledge_report_idempotency_key,
        release_report_request,
    )
    from providers import get_provider, get_full_report_provider, get_provider_status
    from providers.base import ProviderError, ProviderNotConfigured
    from wallet_charges import consume_check, reserve_check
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

    from payanyway import (
        PayAnyWayConfig, PayAnyWayError, create_payment_url,
        verify_check_request, verify_pay_notification, response_signature,
    )
    from payment_orders import (
        create_payment_order, get_payment_order, settle_payment_order,
    )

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
    expose_headers=["X-AutoCheck-Idempotency-Terminal"],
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
    request_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
    request_hash = short_report_request_hash(vin=car.vin, plate=car.plate)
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



def _payanyway_enabled() -> bool:
    return os.getenv("PAYANYWAY_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}


def _payanyway_config() -> PayAnyWayConfig:
    if not _payanyway_enabled():
        raise PayAnyWayError("Приём платежей временно отключён")
    return PayAnyWayConfig.from_env()


async def _payanyway_payload(request: Request) -> dict[str, str]:
    payload = dict(request.query_params)
    raw = (await request.body()).decode("utf-8", errors="replace")
    if raw:
        for key, values in parse_qs(raw, keep_blank_values=True).items():
            if values:
                payload[key] = values[-1]
    return payload


def _payanyway_xml(*, config: PayAnyWayConfig, transaction_id: str,
                   result_code: str, amount: str = "", description: str = "") -> Response:
    signature = response_signature(
        result_code=result_code,
        merchant_id=config.merchant_id,
        transaction_id=transaction_id,
        config=config,
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<MNT_RESPONSE>'
        f'<MNT_ID>{xml_escape(config.merchant_id)}</MNT_ID>'
        f'<MNT_TRANSACTION_ID>{xml_escape(transaction_id)}</MNT_TRANSACTION_ID>'
        f'<MNT_RESULT_CODE>{xml_escape(result_code)}</MNT_RESULT_CODE>'
        f'<MNT_DESCRIPTION>{xml_escape(description)}</MNT_DESCRIPTION>'
        + (f'<MNT_AMOUNT>{xml_escape(amount)}</MNT_AMOUNT>' if amount else '')
        + f'<MNT_SIGNATURE>{signature}</MNT_SIGNATURE>'
        '</MNT_RESPONSE>'
    )
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@app.post("/payments/payanyway/create")
def create_payanyway_checkout(account=Depends(current_account)):
    """Create a durable 180 RUB order before redirecting the customer to MONETA."""
    try:
        config = _payanyway_config()
        order = create_payment_order(account_id=account["account_id"])
        payment_url = create_payment_url(
            config=config,
            transaction_id=order["transaction_id"],
            amount=order["amount"],
            subscriber_id=account["account_id"],
            description="Полный отчёт AutoCheck",
        )
    except PayAnyWayError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except Exception as error:
        logger.exception("Could not create PayAnyWay order")
        raise HTTPException(status_code=503, detail="Не удалось создать заказ на оплату") from error
    return {"order": order, "payment_url": payment_url}


@app.api_route("/payments/payanyway/check", methods=["GET", "POST"])
async def payanyway_check(request: Request):
    """MONETA Check URL: only existing pending orders may proceed to payment."""
    try:
        config = _payanyway_config()
        payload = await _payanyway_payload(request)
        transaction_id = str(payload.get("MNT_TRANSACTION_ID", "")).strip()
        if not verify_check_request(payload, config):
            return _payanyway_xml(config=config, transaction_id=transaction_id,
                                   result_code="500", description="Invalid request signature")
        order = get_payment_order(transaction_id)
        if order is None or order["currency"] != "RUB":
            return _payanyway_xml(config=config, transaction_id=transaction_id,
                                   result_code="500", description="Order not found")
        if order["status"] == "paid":
            return _payanyway_xml(config=config, transaction_id=transaction_id,
                                   result_code="200", amount="180.00", description="Order paid")
        if order["status"] != "pending":
            return _payanyway_xml(config=config, transaction_id=transaction_id,
                                   result_code="500", description="Order is not active")
        supplied_amount = payload.get("MNT_AMOUNT")
        if supplied_amount:
            try:
                if float(supplied_amount) != 180.0:
                    return _payanyway_xml(config=config, transaction_id=transaction_id,
                                           result_code="500", description="Amount mismatch")
            except ValueError:
                return _payanyway_xml(config=config, transaction_id=transaction_id,
                                       result_code="500", description="Invalid amount")
        return _payanyway_xml(config=config, transaction_id=transaction_id,
                               result_code="402", amount="180.00", description="Order created, but not paid")
    except PayAnyWayError:
        # Keep the integration closed when it is disabled or misconfigured.
        return Response(content="FAIL", status_code=503, media_type="text/plain")


@app.api_route("/payments/payanyway/notify", methods=["GET", "POST"])
async def payanyway_notify(request: Request):
    """MONETA Pay URL: verify exact order, amount and signature before crediting."""
    try:
        config = _payanyway_config()
        payload = await _payanyway_payload(request)
        transaction_id = str(payload.get("MNT_TRANSACTION_ID", "")).strip()
        order = get_payment_order(transaction_id)
        if order is None:
            return Response(content="FAIL", status_code=402, media_type="text/plain")
        verified = verify_pay_notification(
            payload=payload,
            config=config,
            expected_transaction_id=transaction_id,
            expected_amount="180.00",
        )
        settle_payment_order(
            transaction_id=transaction_id,
            operation_id=verified["operation_id"],
        )
        return _payanyway_xml(config=config, transaction_id=transaction_id,
                               result_code="200", amount="180.00", description="Order paid")
    except (PayAnyWayError, ValueError) as error:
        logger.warning("Rejected PayAnyWay payment notification: %s", error)
        return Response(content="FAIL", status_code=402, media_type="text/plain")
    except Exception:
        logger.exception("PayAnyWay payment settlement failed")
        return Response(content="FAIL", status_code=500, media_type="text/plain")


class ReportKeyPreparation(CarRequest):
    force_refresh: bool = False


class ReportKeyAcknowledgement(CarRequest):
    idempotency_key: str


@app.post("/check-car/full/prepare")
def prepare_full_report_key(
    payload: ReportKeyPreparation,
    http_request: Request,
    account=Depends(current_account),
):
    """Return the safe replay key, or rotate it for an explicit fresh report."""
    enforce_rate_limit(http_request, action="full_report_prepare", limit=10, window_seconds=300)
    request_hash = report_request_hash(vin=payload.vin, plate=payload.plate)
    try:
        key = prepare_report_idempotency_key(
            account_id=account["account_id"],
            request_hash=request_hash,
            force_refresh=payload.force_refresh,
        )
    except InsufficientWalletBalanceError as error:
        raise HTTPException(status_code=402, detail=str(error)) from error
    except Exception as error:
        logger.exception("Could not prepare full-report idempotency key")
        raise HTTPException(
            status_code=503,
            detail="Не удалось подготовить безопасный повтор покупки. Попробуйте позже.",
        ) from error
    return {"idempotency_key": key}


@app.post("/check-car/full/acknowledge")
def acknowledge_full_report_key(
    payload: ReportKeyAcknowledgement,
    http_request: Request,
    account=Depends(current_account),
):
    """Acknowledge a terminal request without retiring a successful purchase key."""
    enforce_rate_limit(http_request, action="full_report_acknowledge", limit=10, window_seconds=300)
    try:
        key = validate_idempotency_key(payload.idempotency_key)
        request_hash = report_request_hash(vin=payload.vin, plate=payload.plate)
        acknowledged = acknowledge_report_idempotency_key(
            account_id=account["account_id"],
            request_hash=request_hash,
            idempotency_key=key,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Could not acknowledge full-report idempotency key")
        raise HTTPException(
            status_code=503,
            detail="Не удалось подтвердить получение отчёта. Повторите позже.",
        ) from error
    return {"acknowledged": acknowledged}


@app.post("/check-car/full")
def check_car_full(
    car: CarRequest,
    http_request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    account=Depends(current_account),
):
    """Return one persisted full-report result for each authenticated request key."""
    # Legacy APKs omit Idempotency-Key. Resolve those requests through the
    # same account+vehicle purchase slot used by /prepare, so old and new clients
    # converge on one durable key and cannot charge twice after a lost response.
    enforce_rate_limit(http_request, action="full_report", limit=3, window_seconds=300)
    account_id = account["account_id"]
    request_hash = report_request_hash(vin=car.vin, plate=car.plate)
    if idempotency_key is None or not idempotency_key.strip():
        try:
            request_key = prepare_report_idempotency_key(
                account_id=account_id,
                request_hash=request_hash,
            )
        except InsufficientWalletBalanceError as error:
            raise HTTPException(status_code=402, detail=str(error)) from error
        except Exception as error:
            logger.exception("Could not prepare legacy full-report purchase key")
            raise HTTPException(
                status_code=503,
                detail="Не удалось безопасно подготовить покупку полного отчёта. Попробуйте позже.",
            ) from error
    else:
        try:
            request_key = validate_idempotency_key(idempotency_key)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    request_state = claim_report_request(
        account_id=account_id,
        idempotency_key=request_key,
        request_hash=request_hash,
    )
    if request_state["status"] == "quota_exceeded":
        raise HTTPException(
            status_code=503,
            detail="Временный лимит хранения операций достигнут. Обратитесь в поддержку.",
            headers={"Retry-After": "3600"},
        )
    if request_state["status"] == "completed":
        return request_state["response"]
    if request_state["status"] == "expired":
        raise HTTPException(
            status_code=410,
            detail="Срок хранения отчёта истёк. Для новой проверки обратитесь в поддержку.",
            headers={"X-AutoCheck-Idempotency-Terminal": "true"},
        )
    if request_state["status"] == "failed":
        raise HTTPException(
            status_code=request_state["error_status"],
            detail=request_state["error_detail"],
            headers={"X-AutoCheck-Idempotency-Terminal": "true"},
        )
    if request_state["status"] == "key_conflict":
        raise HTTPException(
            status_code=409,
            detail="Этот Idempotency-Key уже использован для другого автомобиля",
        )
    if request_state["status"] == "in_progress":
        raise HTTPException(
            status_code=409,
            detail="Запрос полного отчёта с этим ключом ещё выполняется",
            headers={"Retry-After": "2"},
        )

    owner_token = request_state["owner_token"]

    def raise_terminal_failure(status_code: int, detail: str) -> None:
        outcome = fail_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
            error_status=status_code,
            error_detail=detail,
        )
        if outcome.get("status") == "failed" and outcome.get("persisted_by_other_owner"):
            # Another worker already stored the terminal result. Replay that
            # exact outcome rather than returning this stale worker's error.
            raise HTTPException(
                status_code=outcome["error_status"],
                detail=outcome["error_detail"],
                headers={"X-AutoCheck-Idempotency-Terminal": "true"},
            )
        if outcome.get("status") != "failed":
            # This worker lost its lease. Do not label an unpersisted failure
            # terminal; the client must retry with the same key.
            raise HTTPException(
                status_code=409,
                detail="Обработка запроса перешла другому процессу; повторите запрос с тем же ключом",
                headers={"Retry-After": "2"},
            )
        raise HTTPException(
            status_code=status_code,
            detail=detail,
            headers={"X-AutoCheck-Idempotency-Terminal": "true"},
        )

    try:
        # Reserve a wallet check atomically before any billable supplier call.
        # Same-key retries reuse their hold; distinct keys cannot reserve the
        # same final check. The hold is finalized on success or refunded on a
        # terminal provider/validation failure.
        reservation = reserve_check(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
        )
        if not reservation.get("success"):
            raise HTTPException(
                status_code=409,
                detail="Владение запросом изменилось; повторите запрос с тем же ключом",
                headers={"Retry-After": "2"},
            )
    except ValueError:
        release_outcome = release_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
        )
        if release_outcome.get("status") == "completed":
            return release_outcome["response"]
        if release_outcome.get("status") == "failed":
            raise HTTPException(
                status_code=release_outcome["error_status"],
                detail=release_outcome["error_detail"],
                headers={"X-AutoCheck-Idempotency-Terminal": "true"},
            )
        if release_outcome.get("status") != "released":
            raise HTTPException(
                status_code=409,
                detail="Состояние покупки изменилось; повторите запрос с тем же ключом",
                headers={"Retry-After": "2"},
            )
        raise HTTPException(
            status_code=402,
            detail="Недостаточно проверок на балансе для полного отчёта",
        )

    try:
        provider = get_full_report_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник полного отчёта не выбран")
        provider_result = provider.get_report(vin=car.vin, plate=car.plate)
    except ValueError as error:
        raise_terminal_failure(400, str(error))
    except ProviderError as error:
        raise_terminal_failure(502, str(error))
    except Exception:
        detail = "Не удалось получить полный отчёт от поставщика данных"
        raise_terminal_failure(502, detail)

    provider_pdf_url = None
    provider_pdf_url_expires_at = None
    try:
        if getattr(provider, "name", "") == "antiperekup":
            vehicle = provider_result.get("vehicle")
            provider_pdf_url = provider_result.get("pdf_url")
            provider_pdf_url_expires_at = provider_result.get("pdf_url_expires_at")
            if not isinstance(vehicle, dict) or not provider_pdf_url:
                raise ValueError("Антиперекуп не вернул готовый PDF полного отчёта")
            normalized_report = {
                "vehicle": vehicle,
                "sections": {},
                "generated_at": datetime.now().astimezone().isoformat(),
                "provider_report_id": provider_result.get("request_id"),
                "pdf_available_until": provider_result.get("pdf_available_until"),
            }
        else:
            report_data = provider_result.get("report") if isinstance(provider_result, dict) else None
            if not has_meaningful_report_data(report_data):
                raise ValueError("Поставщик не вернул содержательные данные отчёта")
            normalized_report = normalize_apipoint_report(
                report_data,
                vin=provider_result.get("vin") or car.vin,
                plate=provider_result.get("plate") or car.plate,
            )
        response = {
            "status": "full",
            "vin": provider_result.get("vin") or car.vin,
            "plate": provider_result.get("plate") or car.plate,
            "provider": provider_result.get("provider"),
            "provider_price_rub": provider_result.get("price"),
            "provider_pdf_url": provider_pdf_url,
            "provider_pdf_url_expires_at": provider_pdf_url_expires_at,
            "report": normalized_report,
            "message": "Полный отчёт получен.",
        }
        serialized_response = json.dumps(response, ensure_ascii=False, allow_nan=False)
        if len(serialized_response.encode("utf-8")) > 2_000_000:
            raise ValueError("Нормализованный отчёт превышает допустимый размер хранения")
    except Exception:
        detail = "Не удалось обработать полный отчёт; проверка не списана"
        raise_terminal_failure(502, detail)

    try:
        completion = complete_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
            response=response,
        )
    except ValueError as error:
        raise_terminal_failure(402, str(error))

    if completion["status"] != "completed":
        raise HTTPException(
            status_code=409,
            detail="Не удалось подтвердить результат запроса; повторите его с тем же ключом",
            headers={"Retry-After": "2"},
        )
    return completion["response"]
