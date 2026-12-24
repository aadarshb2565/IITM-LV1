FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN adduser --disabled-password --gecos '' appuser
COPY services/warehouse_reader/pyproject.toml /app/services/warehouse_reader/pyproject.toml
COPY services/warehouse_reader/warehouse_reader /app/services/warehouse_reader/warehouse_reader
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/warehouse_reader
ENV PYTHONPATH=/app/services/warehouse_reader
USER appuser
EXPOSE 8091
CMD ["uvicorn", "warehouse_reader.main:app", "--host", "0.0.0.0", "--port", "8091"]
