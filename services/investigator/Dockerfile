FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN adduser --disabled-password --gecos '' appuser && mkdir -p /data /reports/out && chmod -R 777 /data /reports
COPY services/investigator/pyproject.toml /app/services/investigator/pyproject.toml
COPY services/investigator/investigator /app/services/investigator/investigator
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e /app/services/investigator
COPY config /config
COPY prompts /prompts
COPY knowledge /knowledge
ENV PYTHONPATH=/app/services/investigator
USER appuser
EXPOSE 8088
CMD ["uvicorn", "investigator.api.main:app", "--host", "0.0.0.0", "--port", "8088"]
