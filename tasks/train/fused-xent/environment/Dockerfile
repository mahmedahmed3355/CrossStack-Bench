# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# PyTorch 2.5.1 with the CUDA 12.4 toolkit (nvcc) and cuDNN 9, pinned. A GPU is needed at run time, for the
# agent and for the tests; the image itself builds without one.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel
RUN apt-get update && apt-get install -y --no-install-recommends procps tmux \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir ninja==1.11.1.1 numpy==2.1.3
ENV CUDA_HOME=/usr/local/cuda PATH=/usr/local/cuda/bin:$PATH CUBLAS_WORKSPACE_CONFIG=:4096:8
RUN useradd --uid 1000 --create-home --shell /bin/bash agent
WORKDIR /app
COPY app/ /app/
RUN mkdir -p /app/build /app/runs && chown -R 1000:1000 /app
