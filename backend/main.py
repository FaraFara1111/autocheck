import hashlib
import json
import os
import re
import time
from collections import defaultdict, deque
from datetime import datetime


from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, field_validator, model_validator

try:
    from .report import (
        build_empty_report,
        has_meaningful_report_data,
        normalize_apipoint_report,
    )
    from .providers import get_provider, get_provider_status
    from .providers.base import ProviderError, ProviderNotConfigured
    from .report_idempotency import (
        claim_report_request,
        complete_report_request,
        fail_report_request,
        release_report_request,
        validate_idempotency_key,
    )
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
except ImportError:
    # Also supports running Uvicorn from inside the backend folder.
    from report import (
        build_empty_report,
        has_meaningful_report_data,
        normalize_apipoint_report,
    )
    from providers import get_provider, get_provider_status
    from providers.base import ProviderError, ProviderNotConfigured
    from report_idempotency import (
        claim_report_request,
        complete_report_request,
        fail_report_request,
        release_report_request,
        validate_idempotency_key,
    )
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

app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.5.0",
)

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


# Lightweight per-process throttling for development/single-worker deployments.
# Use a shared rate-limit store (for example Redis) behind multiple workers in production.
_RATE_LIMIT_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def enforce_rate_limit(request: Request, *, action: str, limit: int, window_seconds: int) -> None:
    client_host = request.client.host if request.client else "unknown"
    key = f"{action}:{client_host}"
    now = time.monotonic()
    bucket = _RATE_LIMIT_BUCKETS[key]
    while bucket and now - bucket[0] > window_seconds:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            status_code=429,
            detail="Слишком много попыток. Попробуйте позже.",
            headers={"Retry-After": str(window_seconds)},
        )
    bucket.append(now)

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
def check_car(car: CarRequest, http_request: Request):
    """Paid-by-provider preliminary check; no user wallet debit is made."""
    enforce_rate_limit(http_request, action="short_report", limit=10, window_seconds=300)
    try:
        provider = get_provider()
        if provider is None or not hasattr(provider, "get_precheck"):
            raise ProviderNotConfigured("Источник предварительной проверки не настроен")
        precheck = provider.get_precheck(vin=car.vin, plate=car.plate)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="Не удалось получить краткий отчёт от поставщика данных",
        ) from error

    vin = precheck.get("vin") or car.vin
    vin_result = decode_vin_with_nhtsa(vin) if vin else None
    vehicle = (
        vin_result.get("data")
        if vin_result and vin_result.get("data")
        else None
    )
    return {
        "status": "short",
        "vin": vin,
        "plate": precheck.get("plate") or car.plate,
        "provider": precheck.get("provider"),
        "provider_price_rub": precheck.get("price"),
        "precheck": precheck.get("data"),
        "report": build_empty_report(vehicle=vehicle, vin_decode=vin_result),
        "message": "Предварительная проверка ApiPoint выполнена. Для полной истории закажите полный отчёт.",
    }

@app.post("/check-car/full")
def check_car_full(
    car: CarRequest,
    http_request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    account=Depends(current_account),
):
    """Return one persisted full-report result for each authenticated request key."""
    try:
        request_key = validate_idempotency_key(idempotency_key)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    account_id = account["account_id"]
    request_payload = json.dumps(
        {"vin": car.vin, "plate": car.plate},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    request_hash = hashlib.sha256(request_payload.encode("utf-8")).hexdigest()
    request_state = claim_report_request(
        account_id=account_id,
        idempotency_key=request_key,
        request_hash=request_hash,
    )
    if request_state["status"] == "completed":
        return request_state["response"]
    if request_state["status"] == "failed":
        raise HTTPException(
            status_code=request_state["error_status"],
            detail=request_state["error_detail"],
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
    try:
        enforce_rate_limit(http_request, action="full_report", limit=3, window_seconds=300)
    except HTTPException:
        release_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
        )
        raise

    def fail(status_code: int, detail: str) -> None:
        outcome = fail_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
            error_status=status_code,
            error_detail=detail,
        )
        if outcome.get("status") != "failed":
            # The lease changed while this worker was running. The caller must
            # retry with the same key to receive the new owner's saved result.
            raise HTTPException(
                status_code=409,
                detail="Обработка запроса перешла другому процессу; повторите запрос с тем же ключом",
                headers={"Retry-After": "2"},
            )

    balance = get_wallet_balance(account_id=account_id)
    if balance["total_checks"] < 1:
        detail = "Недостаточно проверок на балансе для полного отчёта"
        fail(402, detail)
        raise HTTPException(status_code=402, detail=detail)

    try:
        provider = get_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник автомобильных данных не выбран")
        provider_result = provider.get_report(vin=car.vin, plate=car.plate)
    except ValueError as error:
        fail(400, str(error))
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderError as error:
        fail(502, str(error))
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        detail = "Не удалось получить полный отчёт от поставщика данных"
        fail(502, detail)
        raise HTTPException(
            status_code=502,
            detail=detail,
        ) from error

    report_data = provider_result.get("report") if isinstance(provider_result, dict) else None
    if not has_meaningful_report_data(report_data):
        detail = "Поставщик не вернул содержательные данные отчёта; проверка не списана"
        fail(502, detail)
        raise HTTPException(
            status_code=502,
            detail=detail,
        )

    try:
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
            "report": normalized_report,
            "provider_raw": report_data,
            "message": "Полный отчёт получен. Неопознанные поля сохранены в исходных данных поставщика.",
        }
        json.dumps(response, ensure_ascii=False, allow_nan=False)
    except Exception as error:
        detail = "Не удалось обработать полный отчёт; проверка не списана"
        fail(502, detail)
        raise HTTPException(status_code=502, detail=detail) from error

    try:
        completion = complete_report_request(
            account_id=account_id,
            idempotency_key=request_key,
            owner_token=owner_token,
            response=response,
        )
    except ValueError as error:
        fail(402, str(error))
        raise HTTPException(status_code=402, detail=str(error)) from error

    if completion["status"] != "completed":
        raise HTTPException(
            status_code=409,
            detail="Не удалось подтвердить результат запроса; повторите его с тем же ключом",
            headers={"Retry-After": "2"},
        )
    return completion["response"]
