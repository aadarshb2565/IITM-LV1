FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace
RUN apt-get update && apt-get install -y --no-install-recommends git curl make && rm -rf /var/lib/apt/lists/*
COPY services/tools/requirements.txt /tmp/tools-requirements.txt
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r /tmp/tools-requirements.txt
# Install local packages for tests
COPY services/investigator/pyproject.toml /tmp/investigator/pyproject.toml
COPY services/investigator/investigator /tmp/investigator/investigator
COPY services/gateway/pyproject.toml /tmp/gateway/pyproject.toml
COPY services/gateway/gateway /tmp/gateway/gateway
COPY services/warehouse_reader/pyproject.toml /tmp/warehouse_reader/pyproject.toml
COPY services/warehouse_reader/warehouse_reader /tmp/warehouse_reader/warehouse_reader
COPY services/change_log/pyproject.toml /tmp/change_log/pyproject.toml
COPY services/change_log/change_log /tmp/change_log/change_log
COPY services/injector/pyproject.toml /tmp/injector/pyproject.toml
COPY services/injector/injector /tmp/injector/injector
RUN pip install --no-cache-dir -e /tmp/investigator -e /tmp/gateway -e /tmp/warehouse_reader -e /tmp/change_log -e /tmp/injector
CMD ["bash"]
