import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, field_validator, model_validator

try:
    from .report import build_empty_report
    from .vin_decoder import decode_vin_with_nhtsa
except ImportError:
    # Also supports running Uvicorn from inside the backend folder.
    from report import build_empty_report
    from vin_decoder import decode_vin_with_nhtsa

app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.4.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Russian registration plates use only these letters.
PLATE_LETTERS = "АВЕКМНОРСТУХABEKMHOPCTYX"
PLATE_PATTERN = re.compile(
    rf"[{PLATE_LETTERS}]\d{{3}}[{PLATE_LETTERS}]{{2}}\d{{2,3}}"
)
VIN_PATTERN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")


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
        # Accept a plate typed with spaces or a hyphen, e.g. А123АА 777.
        return re.sub(r"[\s-]", "", value)

    @model_validator(mode="after")
    def check_car_data(self):
        if not self.vin and not self.plate:
            raise ValueError("Укажите VIN или госномер автомобиля")

        if self.vin and not VIN_PATTERN.fullmatch(self.vin):
            raise ValueError(
                "VIN должен содержать 17 символов и не содержать I, O или Q"
            )

        if self.plate and not PLATE_PATTERN.fullmatch(self.plate):
            raise ValueError(
                "Неверный формат госномера. Пример: А123АА777"
            )

        return self


@app.get("/")
def home():
    return {
        "status": "online",
        "project": "AutoCheck",
        "api_version": app.version,
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/check-car")
def check_car(car: CarRequest):
    vin_result = decode_vin_with_nhtsa(car.vin) if car.vin else None
    vehicle = (
        vin_result.get("data")
        if vin_result and vin_result.get("data")
        else None
    )

    return {
        "status": "partial",
        "vin": car.vin,
        "plate": car.plate,
        "report": build_empty_report(
            vehicle=vehicle,
            vin_decode=vin_result,
        ),
        "message": (
            vin_result["message"]
            if vin_result
            else "Госномер принят. Источники проверки по госномеру пока не подключены."
        ),
    }
