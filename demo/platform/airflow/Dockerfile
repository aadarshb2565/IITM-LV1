FROM apache/airflow:2.9.3-python3.11
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git build-essential && rm -rf /var/lib/apt/lists/*
USER airflow
COPY demo/platform/airflow/requirements.txt /requirements.txt
RUN pip install --no-cache-dir -r /requirements.txt
COPY demo/platform/dbt /opt/dbt
COPY demo/platform/airflow/dags /opt/airflow/dags
ENV DBT_PROFILES_DIR=/opt/dbt
