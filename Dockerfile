# syntax=docker/dockerfile:1
# Python API + pipeline worker image (shared by api, migrate and worker services).
# ecCodes 2.51 ships bundled native libraries in the Linux wheel (eccodeslib),
# so no system GRIB libraries are required in this slim base image.

FROM python:3.15-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NWI_DATA_DIR=/data \
    NWI_GEOGRAPHY_DIR=/app/datasets/geography \
    NWI_PARAMETER_CONFIG=/app/datasets/parameter-config/parameters.json \
    NWI_API_HOST=0.0.0.0 \
    NWI_API_PORT=8000

WORKDIR /app

COPY packages/weather-utils ./packages/weather-utils
COPY workers/ingestion ./workers/ingestion
COPY workers/processing ./workers/processing
COPY workers/scheduling ./workers/scheduling
COPY apps/api ./apps/api
COPY alembic.ini ./
COPY migrations ./migrations
COPY datasets ./datasets
COPY scripts/provision_db_role.py ./scripts/provision_db_role.py

# Install local packages in dependency order. The [all] extra covers the
# PostgreSQL driver and Azure Blob/Identity clients for the container stack.
RUN pip install --upgrade pip \
    && pip install "./packages/weather-utils[all]" \
    && pip install ./workers/ingestion \
    && pip install ./workers/processing \
    && pip install ./workers/scheduling ./apps/api \
    && useradd --create-home --uid 10001 nwi \
    && mkdir -p /data \
    && chown -R nwi:nwi /app /data

USER nwi

EXPOSE 8000

CMD ["nwi-api"]
