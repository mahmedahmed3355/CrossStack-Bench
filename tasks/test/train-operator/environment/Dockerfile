# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl openssl procps tmux \
    && rm -rf /var/lib/apt/lists/*
# etcd, kube-apiserver and kubectl, as the Kubernetes project packs them for tests of controllers.
RUN curl -fsSL --retry 5 -o /tmp/k8s.tar.gz https://github.com/kubernetes-sigs/controller-tools/releases/download/envtest-v1.34.1/envtest-v1.34.1-linux-amd64.tar.gz \
    && echo "c8500090806ed5ce4064eeeb2a5666476a5168c1f4ff0eadd54fe59b22c4baa7  /tmp/k8s.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/k8s.tar.gz -C /usr/local/bin --strip-components=2 --no-same-owner && rm /tmp/k8s.tar.gz
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && pip install --no-cache-dir --no-deps --index-url https://download.pytorch.org/whl/cpu torch==2.9.1
RUN useradd --uid 1000 --create-home --shell /bin/bash agent
WORKDIR /app
COPY app/ /app/
RUN chown -R 1000:1000 /app
# forge runs this again for every episode, with its seed. The data made here is for runners without seeds.
COPY make_data.py /opt/make_data.py
RUN chmod 700 /opt/make_data.py && python3 /opt/make_data.py
