# Build the Flutter web client using the official Flutter SDK source.
# Cirrus Labs stopped publishing new Flutter images in 2026, so use a known
# existing base image and pin the SDK itself to the version used by CI.
FROM ghcr.io/cirruslabs/flutter:3.44.0 AS web-build
WORKDIR /app
RUN git clone --depth 1 --branch 3.50.3 https://github.com/flutter/flutter.git /opt/flutter
ENV PATH="/opt/flutter/bin:${PATH}"
RUN flutter --version
COPY pubspec.yaml pubspec.lock ./
RUN flutter pub get
COPY . .
RUN flutter build web --release

# Run the existing FastAPI API and serve the built web client.
FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY --from=web-build /app/build/web ./build/web
EXPOSE 8000
CMD ["sh", "-c", "python -m backend.register_telegram_webhook || echo \"Telegram webhook registration skipped or failed; API will still start\"; exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
