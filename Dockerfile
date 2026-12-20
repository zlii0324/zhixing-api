# Builder includes the C toolchain for platforms where asyncmy has no wheel.
FROM python:3.12-bookworm AS build
WORKDIR /build
COPY requirements.lock .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.lock

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.lock .
COPY --from=build /wheels /wheels
RUN pip install --no-index --find-links=/wheels -r requirements.lock && pip check && rm -rf /wheels
COPY alembic.ini .
COPY app app
COPY migrations migrations
COPY scripts scripts
USER 10001:10001
EXPOSE 8001
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
