FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN adduser --disabled-password --gecos '' appuser
COPY services/serving_api/pyproject.toml /app/services/serving_api/pyproject.toml
COPY services/serving_api/serving_api /app/services/serving_api/serving_api
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/serving_api
ENV PYTHONPATH=/app/services/serving_api
USER appuser
EXPOSE 8102
CMD ["uvicorn", "serving_api.main:app", "--host", "0.0.0.0", "--port", "8102"]
