# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl procps sqlite3 tmux \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN useradd --uid 1000 --create-home --shell /bin/bash agent
WORKDIR /app
COPY app/ /app/
RUN chown -R 1000:1000 /app
# forge runs this again for every episode, with its seed. The examples made here are for runners without seeds.
COPY make_examples.py /opt/make_examples.py
RUN chmod 700 /opt/make_examples.py && python3 /opt/make_examples.py
