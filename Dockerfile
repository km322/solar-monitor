FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 SOLAR_IN_DOCKER=1 SOLAR_DATA_DIR=/data SOLAR_PORT=8080

WORKDIR /app
RUN pip install --no-cache-dir --only-binary=:all: "opower>=0.25" \
    && useradd solar \
    && install -d -o solar -g solar /data

COPY LICENSE Dockerfile config.toml ./
COPY docker docker
COPY solar_monitor solar_monitor
RUN chmod -R a+rX . && python -c "import opower, solar_monitor.run"

HEALTHCHECK --start-period=60s CMD ["python", "docker/healthcheck.py"]
ENTRYPOINT ["python", "-m", "docker.entrypoint"]
