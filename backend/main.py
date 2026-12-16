import os
import re
import uuid
from datetime import datetime


from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, field_validator, model_validator

try:
    from .abuse_controls import (
        AbuseControlStorageError,
        ProviderBudgetExceeded,
        RateLimitExceeded,
        check_rate_limit,
        client_address,
        client_network_key,
        configured_budget,
        provider_price_to_minor,
        release_provider_spend,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from .report import build_empty_report, normalize_apipoint_report
    from .providers import get_provider, get_provider_status
    from .providers.base import ProviderError, ProviderNotConfigured
    from .wallet_charges import consume_check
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
    from abuse_controls import (
        AbuseControlStorageError,
        ProviderBudgetExceeded,
        RateLimitExceeded,
        check_rate_limit,
        client_address,
        client_network_key,
        configured_budget,
        provider_price_to_minor,
        release_provider_spend,
        reserve_provider_spend,
        settle_provider_spend,
    )
    from report import build_empty_report, normalize_apipoint_report
    from providers import get_provider, get_provider_status
    from providers.base import ProviderError, ProviderNotConfigured
    from wallet_charges import consume_check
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
    allow_headers=["Authorization", "Content-Type"],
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
def check_car(car: CarRequest, http_request: Request):
    """Free-to-user preliminary report guarded by durable provider-spend controls."""
    enforce_rate_limit(http_request, action="short_report", limit=10, window_seconds=300)
    try:
        estimated_cost, daily_cap, total_cap = configured_budget()
        request_id = str(uuid.uuid4())
        reserve_provider_spend(
            request_id=request_id,
            amount_minor=estimated_cost,
            daily_cap_minor=daily_cap,
            total_cap_minor=total_cap,
        )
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

    try:
        provider = get_provider()
        if provider is None or not hasattr(provider, "get_precheck"):
            raise ProviderNotConfigured("Источник предварительной проверки не настроен")
        precheck = provider.get_precheck(vin=car.vin, plate=car.plate)
    except ValueError as error:
        try:
            release_provider_spend(request_id=request_id)
        except AbuseControlStorageError as storage_error:
            raise HTTPException(status_code=503, detail="Хранилище лимита расходов недоступно") from storage_error
        raise HTTPException(status_code=400, detail=str(error)) from error
    except ProviderNotConfigured as error:
        try:
            release_provider_spend(request_id=request_id)
        except AbuseControlStorageError as storage_error:
            raise HTTPException(status_code=503, detail="Хранилище лимита расходов недоступно") from storage_error
        raise HTTPException(status_code=502, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="Не удалось получить краткий отчёт от поставщика данных",
        ) from error

    try:
        settle_provider_spend(
            request_id=request_id,
            actual_amount_minor=provider_price_to_minor(precheck.get("price")),
        )
    except AbuseControlStorageError as error:
        raise HTTPException(
            status_code=503,
            detail="Не удалось сохранить расход поставщика; новый запрос заблокирован",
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
    account=Depends(current_account),
):
    enforce_rate_limit(http_request, action="full_report", limit=3, window_seconds=300)
    """Paid full report: call the provider only for an account with a check,
    and debit exactly one check only after a non-empty provider report arrives.
    """
    balance = get_wallet_balance(account_id=account["account_id"])
    if balance["total_checks"] < 1:
        raise HTTPException(
            status_code=402,
            detail="Недостаточно проверок на балансе для полного отчёта",
        )

    try:
        provider = get_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник автомобильных данных не выбран")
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

    try:
        charge = consume_check(
            account_id=account["account_id"],
            idempotency_key=str(uuid.uuid4()),
        )
    except ValueError as error:
        raise HTTPException(status_code=402, detail=str(error)) from error

    normalized_report = normalize_apipoint_report(
        report_data,
        vin=provider_result.get("vin") or car.vin,
        plate=provider_result.get("plate") or car.plate,
    )
    return {
        "status": "full",
        "vin": provider_result.get("vin") or car.vin,
        "plate": provider_result.get("plate") or car.plate,
        "provider": provider_result.get("provider"),
        "provider_price_rub": provider_result.get("price"),
        "report": normalized_report,
        "provider_raw": report_data,
        "wallet": charge["balance"],
        "message": "Полный отчёт получен. Неопознанные поля сохранены в исходных данных поставщика.",
    }
