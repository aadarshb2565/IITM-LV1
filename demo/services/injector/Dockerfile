FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
 && adduser --disabled-password --gecos '' appuser \
 && git config --system --add safe.directory /opt/pipeline_repo
COPY demo/services/injector/pyproject.toml /app/services/injector/pyproject.toml
COPY demo/services/injector/injector /app/services/injector/injector
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/injector
COPY demo/config /config
ENV PYTHONPATH=/app/services/injector
USER appuser
CMD ["python", "-m", "injector.cli", "list"]
