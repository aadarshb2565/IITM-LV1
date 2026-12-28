FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir prometheus-client==0.21.0 psycopg[binary]==3.2.1
COPY demo/platform/metrics_exporter/exporter.py /app/exporter.py
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/exporter.py"]
