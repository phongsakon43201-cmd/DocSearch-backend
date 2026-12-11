# syntax=docker/dockerfile:1
FROM python:3.12-slim AS wheels
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY requirements-prod.txt ./requirements-prod.txt
RUN python -m pip wheel --wheel-dir /wheels -r requirements-prod.txt

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src
WORKDIR /app
COPY --from=wheels /wheels /wheels
COPY requirements-prod.txt ./requirements-prod.txt
RUN python -m pip install --no-index --find-links=/wheels -r requirements-prod.txt \
    && rm -rf /wheels \
    && groupadd --system --gid 10001 docguru \
    && useradd --system --uid 10001 --gid docguru --home-dir /app --no-create-home docguru
COPY --chown=docguru:docguru src ./src
COPY --chown=docguru:docguru migrations ./migrations
COPY --chown=docguru:docguru scripts/entrypoint.sh scripts/migrate.py ./scripts/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
ENTRYPOINT ["/app/scripts/entrypoint.sh"]
