FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN adduser --disabled-password --gecos '' appuser
COPY services/change_log/pyproject.toml /app/services/change_log/pyproject.toml
COPY services/change_log/change_log /app/services/change_log/change_log
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/change_log
ENV PYTHONPATH=/app/services/change_log
RUN mkdir -p /data && chmod 777 /data
USER appuser
EXPOSE 8103
CMD ["uvicorn", "change_log.main:app", "--host", "0.0.0.0", "--port", "8103"]
