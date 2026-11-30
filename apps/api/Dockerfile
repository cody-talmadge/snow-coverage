FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    API_ENV=production \
    API_DATA_ROOT=/mnt/snow-data \
    API_CONTROL_ROOT=/mnt/snow-control \
    SNOW_MELT_MODEL_CONFIG_DIR=/app/apps/pipeline/model_configs

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/api/src apps/api/src
COPY apps/pipeline/model_configs apps/pipeline/model_configs
RUN pip install --no-cache-dir -e ./apps/api

EXPOSE 8080
CMD ["sh", "-c", "uvicorn snow_melt_api.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
