import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, model_validator

app = FastAPI(
    title="AutoCheck API",
    description="Система проверки автомобилей",
    version="1.3.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Разрешённые буквы российских госномеров
PLATE_LETTERS = "АВЕКМНОРСТУХABEKMHOPCTYX"

class CarRequest(BaseModel):
    vin: str | None = None
    plate: str | None = None

    @model_validator(mode="after")
    def check_car_data(self):
        if self.vin:
            self.vin = self.vin.strip().upper()

        if self.plate:
            self.plate = self.plate.strip().upper()

        if not self.vin and not self.plate:
            raise ValueError("Укажите VIN или госномер автомобиля")

        if self.vin and len(self.vin) != 17:
            raise ValueError("VIN должен содержать 17 символов")

        if self.plate:
            pattern = (
                rf"[{PLATE_LETTERS}]"
                rf"\d{{3}}"
                rf"[{PLATE_LETTERS}]{{2}}"
                rf"\d{{2,3}}"
            )

            if not re.fullmatch(pattern, self.plate):
                raise ValueError(
                    "Неверный формат госномера. "
                    "Пример: А123АА777"
                )

        return self

@app.get("/")
def home():
    return {
        "status": "online",
        "project": "AutoCheck"
    }

@app.post("/check-car")
def check_car(car: CarRequest):
    return {
        "status": "success",
        "vin": car.vin,
        "plate": car.plate,
        "report": {
            "owners": None,
            "accidents": None,
            "mileage": None,
            "technical_inspections": None,
            "insurance": None,
            "taxi": None,
            "avito_ads": None
        },
        "message": "Источники данных пока не подключены"
    }