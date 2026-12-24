# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl procps tmux \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 1000 --create-home --shell /bin/bash agent
WORKDIR /app
COPY app/ /app/
RUN chown -R 1000:1000 /app
# forge runs this again for every episode, with its seed. The file made here is for runners without seeds.
COPY make_env.py /opt/make_env.py
RUN chmod 700 /opt/make_env.py && python3 /opt/make_env.py
