FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    API_DATA_ROOT=/tmp/snow-work \
    SNOW_MELT_CONTROL_ROOT=/mnt/snow-control \
    SNOW_MELT_STATIC_ROOT=/mnt/snow-data/processed/static \
    SNOW_MELT_PUBLISH_MOUNT=/mnt/snow-data \
    SNOW_MELT_PUBLISH_MODE=gcs \
    SNOW_MELT_JOB_KIND=admin

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

COPY apps/pipeline/pyproject.toml apps/pipeline/pyproject.toml
COPY apps/pipeline/src apps/pipeline/src
COPY apps/pipeline/regions apps/pipeline/regions
COPY apps/pipeline/model_configs apps/pipeline/model_configs
RUN pip install --no-cache-dir -e ./apps/pipeline

CMD ["python", "-m", "snow_melt_static.cloud_run_job"]
