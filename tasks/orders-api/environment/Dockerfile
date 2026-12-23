FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends redis-server curl procps tmux \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN useradd --uid 1000 --create-home --shell /bin/bash agent
WORKDIR /app
COPY app/ /app/
RUN mkdir -p /app/run /app/logs && chown -R 1000:1000 /app
