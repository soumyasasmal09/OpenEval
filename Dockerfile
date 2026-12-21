FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENEVAL_RUNS_DIR=/data/runs \
    OPENEVAL_LOG_DIR=/data/logs \
    OPENEVAL_AUTO_UPDATE_DATASETS=false

WORKDIR /app

COPY pyproject.toml README.md ./
COPY openeval ./openeval
RUN python -m pip install --no-cache-dir .

COPY datasets ./datasets
COPY examples ./examples
RUN mkdir -p /data/runs /data/logs

VOLUME ["/data"]

ENTRYPOINT ["python", "-m", "openeval"]
CMD ["run"]
