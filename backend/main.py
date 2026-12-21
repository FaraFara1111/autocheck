import logging
import os
from contextlib import asynccontextmanager
import re
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request as UrlRequest, urlopen
from datetime import datetime
from collections import defaultdict, deque


from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

try:
    from .providers import get_full_report_provider, get_provider_status
    from .providers.base import ProviderError, ProviderNotConfigured
    from .wallet_charges import consume_check
    from .vin_decoder import decode_vin_with_nhtsa
    from .auth import initialize_auth_storage, login_account, register_account, resolve_session, revoke_session
    from .wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from .admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo
    from .telegram_bot import initialize_telegram_storage, process_telegram_update, validate_webhook_secret
    from .register_telegram_webhook import register_webhook
except ImportError:
    # Also supports running Uvicorn from inside the backend folder.
    from providers import get_full_report_provider, get_provider_status
    from providers.base import ProviderError, ProviderNotConfigured
    from wallet_charges import consume_check
    from vin_decoder import decode_vin_with_nhtsa
    from auth import initialize_auth_storage, login_account, register_account, resolve_session, revoke_session
    from wallet import get_wallet_balance, get_wallet_ledger, redeem_promo_code
    from admin import get_admin_overview, list_users, adjust_user_wallet, admin_create_promo
    from telegram_bot import initialize_telegram_storage, process_telegram_update, validate_webhook_secret
    from register_telegram_webhook import register_webhook

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Register Telegram's webhook automatically when production settings exist."""
    required = (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
        "TELEGRAM_WEBHOOK_URL",
    )
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        logging.info(
            "telegram_webhook_registration_skipped missing_environment=%s",
            ",".join(missing),
        )
    else:
        try:
            result = await run_in_threadpool(register_webhook)
            logging.info(
                "telegram_webhook_registered url=%s pending_update_count=%s",
                result.get("url", "configured"),
                result.get("pending_update_count", "unknown"),
            )
        except Exception as error:
            # A temporary Telegram outage must not prevent the API from starting.
            # Log only the exception type; never expose tokens or secret values.
            logging.error(
                "telegram_webhook_registration_failed error_type=%s",
                type(error).__name__,
            )
    yield


app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.5.0",
    lifespan=lifespan,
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


class ProviderPdfRequest(BaseModel):
    url: str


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


def is_admin_account(account: dict, configured_account_id: str | None = None) -> bool:
    """Authorize the configured administrator by immutable account ID only."""
    expected_id = (
        os.getenv("AUTOCHECK_ADMIN_ACCOUNT_ID", "")
        if configured_account_id is None
        else configured_account_id
    ).strip()
    actual_id = str(account.get("account_id", "")).strip()
    return bool(expected_id and actual_id and actual_id == expected_id)


def require_admin(account=Depends(current_account)):
    if not is_admin_account(account):
        raise HTTPException(status_code=403, detail="Доступ только для администратора")
    return account


@app.get("/")
def home():
    # Prefer the Flutter web entry point when the production image includes it.
    web_index = os.path.join(os.path.dirname(os.path.dirname(__file__)), "build", "web", "index.html")
    if os.path.isfile(web_index):
        return FileResponse(web_index)
    # Keep the API health landing response for backend-only deployments.
    return {"status": "online", "project": "AutoCheck", "api_version": app.version}


@app.get("/health")
def health():
    return {"status": "healthy"}

@app.get("/health/database")
def database_health():
    """Verify the configured database and log actionable, secret-safe diagnostics."""
    database_url_configured = bool(os.getenv("DATABASE_URL", "").strip())
    backend = "postgresql" if database_url_configured else "sqlite"
    stage = "auth_schema_initialization"
    try:
        logging.info(
            "database_health_started backend=%s database_url_configured=%s",
            backend,
            database_url_configured,
        )
        initialize_auth_storage()
        stage = "telegram_schema_initialization"
        initialize_telegram_storage()
        stage = "connection_import"
        try:
            from .wallet import _connect
        except ImportError:
            from wallet import _connect
        stage = "sql_connection"
        with _connect() as db:
            row = db.execute("SELECT 1 AS connection_ok").fetchone()
        stage = "sql_result_validation"
        if not row or not row["connection_ok"]:
            raise RuntimeError("Database health query returned an unexpected result")
        logging.info("database_health_succeeded backend=%s", backend)
        return {"status": "healthy", "database": backend, "query": "ok"}
    except Exception as error:
        # Driver errors can include connection URLs; redact credentials before logging.
        safe_error = str(error)
        safe_error = re.sub(
            r"""(?i)(postgres(?:ql)?://)[^\s'"]+""",
            r"\1[REDACTED]",
            safe_error,
        )
        safe_error = re.sub(
            r"(?i)(password|passwd|pwd|user|username)=([^\s,;]+)",
            r"\1=[REDACTED]",
            safe_error,
        )
        logging.error(
            "database_health_failed stage=%s backend=%s database_url_configured=%s "
            "error_type=%s error=%s",
            stage,
            backend,
            database_url_configured,
            type(error).__name__,
            safe_error[:500],
            stack_info=True,
        )
        raise HTTPException(status_code=503, detail="Database connection failed") from error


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

@app.get("/reports/provider-pdf")
def proxy_provider_pdf(url: str):
    """Fetch a signed AntiPerekup PDF server-side to avoid browser cross-origin failures."""
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "antiperekup-app.ru"
        or parsed.path.startswith("/api/b2b/pdf/") is False
        or parsed.username
        or parsed.password
    ):
        raise HTTPException(status_code=400, detail="Недопустимая ссылка на PDF отчёт")

    request = UrlRequest(url, headers={"Accept": "application/pdf"})
    try:
        with urlopen(request, timeout=90) as upstream:
            content_type = upstream.headers.get("Content-Type", "").lower()
            if "application/pdf" not in content_type:
                raise HTTPException(status_code=502, detail="Антиперекуп вернул не PDF документ")
            pdf_bytes = upstream.read(30 * 1024 * 1024 + 1)
    except HTTPError as error:
        raise HTTPException(
            status_code=502,
            detail=f"Антиперекуп не смог отдать PDF (HTTP {error.code})",
        ) from error
    except (URLError, TimeoutError) as error:
        raise HTTPException(status_code=502, detail="Не удалось загрузить PDF из Антиперекупа") from error

    if len(pdf_bytes) > 30 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF отчёт превышает допустимый размер")
    if not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=502, detail="Антиперекуп вернул повреждённый PDF")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="AutoCheck_report.pdf"'},
    )


@app.post("/check-car")
def check_car(
    car: CarRequest,
    http_request: Request,
    account=Depends(current_account),
):
    """Short reports are retired; require authentication before returning that status."""
    enforce_rate_limit(http_request, action="short_report", limit=10, window_seconds=300)
    raise HTTPException(
        status_code=410,
        detail="Краткие проверки отключены. Доступен только полный отчёт за 180 ₽.",
    )


@app.post("/check-car/full")
def check_car_full(
    car: CarRequest,
    http_request: Request,
    account=Depends(current_account),
):
    """Return a full Antiperekup PDF report (or ApiPoint JSON if explicitly selected)."""
    enforce_rate_limit(http_request, action="full_report", limit=3, window_seconds=300)
    balance = get_wallet_balance(account_id=account["account_id"])
    if balance["total_checks"] < 1:
        raise HTTPException(
            status_code=402,
            detail="Недостаточно проверок на балансе для полного отчёта",
        )

    try:
        provider = get_full_report_provider()
        if provider is None:
            raise ProviderNotConfigured("Источник полного отчёта не настроен")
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

    if getattr(provider, "name", "") != "antiperekup":
        raise HTTPException(
            status_code=502,
            detail="В AutoCheck разрешён только поставщик полного отчёта Антиперекуп",
        )

    provider_pdf_url = provider_result.get("pdf_url")
    provider_pdf_url_expires_at = provider_result.get("pdf_url_expires_at")
    vehicle = provider_result.get("vehicle")
    if not isinstance(vehicle, dict) or not provider_pdf_url:
        raise HTTPException(
            status_code=502,
            detail="Антиперекуп не вернул готовый PDF полного отчёта; проверка не списана",
        )
    normalized_report = {
        "vehicle": vehicle,
        "sections": {},
        "generated_at": datetime.now().astimezone().isoformat(),
        "provider_report_id": provider_result.get("request_id"),
        "pdf_available_until": provider_result.get("pdf_available_until"),
    }

    try:
        charge = consume_check(
            account_id=account["account_id"],
            idempotency_key=str(uuid.uuid4()),
        )
    except ValueError as error:
        raise HTTPException(status_code=402, detail=str(error)) from error

    return {
        "status": "full",
        "vin": provider_result.get("vin") or car.vin,
        "plate": provider_result.get("plate") or car.plate,
        "provider": provider_result.get("provider"),
        "provider_price_rub": provider_result.get("price"),
        "provider_pdf_url": str(http_request.base_url).rstrip("/") + "/reports/provider-pdf?url=" + quote(provider_pdf_url, safe=""),
        "provider_pdf_url_expires_at": provider_pdf_url_expires_at,
        "report": normalized_report,
        "wallet": charge["balance"],
        "message": "Полный PDF-отчёт Антиперекуп готов. Откройте оригинальный документ из карточки отчёта.",
    }


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    """Receive Telegram updates; Telegram retries non-2xx responses."""
    if not validate_webhook_secret(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token")
    ):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret")
    try:
        update = await request.json()
    except Exception as error:
        raise HTTPException(status_code=400, detail="Invalid JSON update") from error
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Invalid Telegram update")
    try:
        await run_in_threadpool(process_telegram_update, update)
    except Exception as error:
        raise HTTPException(status_code=500, detail="Telegram update processing failed") from error
    return {"ok": True}


# Serve the Flutter web client from the same origin as the API.
# API routes above take precedence; this mount handles the web app and SPA routes.
_web_build_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "build", "web")
app.mount("/", StaticFiles(directory=_web_build_dir, html=True, check_dir=False), name="web")
