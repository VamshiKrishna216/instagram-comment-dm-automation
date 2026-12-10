FROM node:22-slim AS dashboard
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=dashboard /build/out ./dashboard
USER 65534
CMD ["sh", "-c", "exec uvicorn main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --limit-concurrency 32"]
