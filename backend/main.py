import os
import re
import time
from datetime import datetime
from collections import defaultdict, deque

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, field_validator, model_validator

try:
    from .report import build_empty_report
    from .vin_decoder import decode_vin_with_nhtsa
    from .apipoint import ApiPointError, check_vehicle as apipoint_check_vehicle, get_account_info as apipoint_account_info, is_configured as apipoint_is_configured
    from .auth import login_account, register_account, resolve_session, revoke_session
    from .wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from .admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo
except ImportError:
    # Also supports running Uvicorn from inside the backend folder.
    from report import build_empty_report
    from vin_decoder import decode_vin_with_nhtsa
    from apipoint import ApiPointError, check_vehicle as apipoint_check_vehicle, get_account_info as apipoint_account_info, is_configured as apipoint_is_configured
    from auth import login_account, register_account, resolve_session, revoke_session
    from wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo

app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.6.0",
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
    configured_email = os.getenv("AUTOCHECK_ADMIN_EMAIL", "").strip().lower()
    if not configured_email or account["email"].strip().lower() != configured_email:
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
        "is_admin": bool(os.getenv("AUTOCHECK_ADMIN_EMAIL", "").strip()) and account["email"].strip().lower() == os.getenv("AUTOCHECK_ADMIN_EMAIL", "").strip().lower(),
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


@app.get("/admin/integrations/apipoint")
def admin_apipoint_status(admin=Depends(require_admin)):
    if not apipoint_is_configured():
        return {"configured": False, "connected": False, "message": "Не задан APIPOINT_TOKEN"}
    try:
        info = apipoint_account_info()
        return {
            "configured": True,
            "connected": True,
            "balance": info.get("balance"),
            "sources": info.get("sources", []),
        }
    except ApiPointError as error:
        return {"configured": True, "connected": False, "message": str(error)}


@app.post("/check-car")
def check_car(car: CarRequest):
    apipoint_result = None
    apipoint_error = None

    # apiPoint's documented 'check' source is a paid preliminary lookup.
    # It is called only after an administrator configures APIPOINT_TOKEN.
    if apipoint_is_configured():
        try:
            apipoint_result = apipoint_check_vehicle(vin=car.vin, plate=car.plate)
        except ApiPointError as error:
            apipoint_error = str(error)

    if apipoint_result:
        vehicle = apipoint_result["vehicle"]
        vin_decode = None
        message = "Основные данные автомобиля получены через APIpoint."
    else:
        vin_decode = decode_vin_with_nhtsa(car.vin) if car.vin else None
        vehicle = (
            vin_decode.get("data")
            if vin_decode and vin_decode.get("data")
            else None
        )
        message = apipoint_error or (
            vin_decode["message"]
            if vin_decode
            else "APIpoint пока не настроен. Источники проверки по госномеру не подключены."
        )

    report = build_empty_report(vehicle=vehicle, vin_decode=vin_decode)
    if apipoint_result:
        report["sections"]["apipoint_check"] = {
            "status": "found",
            "message": "Основные характеристики получены через APIpoint.",
            "source": "apiPoint",
            "checked_at": datetime.utcnow().isoformat() + "Z",
            "data": vehicle,
        }
    elif apipoint_error:
        report["sections"]["apipoint_check"] = {
            "status": "error",
            "message": apipoint_error,
            "source": "apiPoint",
            "checked_at": datetime.utcnow().isoformat() + "Z",
            "data": None,
        }

    return {
        "status": "partial",
        "vin": car.vin,
        "plate": car.plate,
        "report": report,
        "message": message,
    }
