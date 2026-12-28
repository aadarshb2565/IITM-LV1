FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
 && adduser --disabled-password --gecos '' appuser \
 && git config --system --add safe.directory /opt/app_repo \
 && git config --system --add safe.directory /opt/pipeline_repo
COPY services/gateway/pyproject.toml /app/services/gateway/pyproject.toml
COPY services/gateway/gateway /app/services/gateway/gateway
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/gateway
COPY config /config
ENV PYTHONPATH=/app/services/gateway
USER appuser
EXPOSE 8090
CMD ["uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8090"]
