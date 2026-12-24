FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN adduser --disabled-password --gecos '' appuser && mkdir -p /data && chown appuser:appuser /data
COPY services/source_api/pyproject.toml /app/services/source_api/pyproject.toml
COPY services/source_api/source_api /app/services/source_api/source_api
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/source_api
ENV PYTHONPATH=/app/services/source_api
RUN mkdir -p /data && chmod 777 /data
USER appuser
EXPOSE 8101
CMD ["uvicorn", "source_api.main:app", "--host", "0.0.0.0", "--port", "8101"]
