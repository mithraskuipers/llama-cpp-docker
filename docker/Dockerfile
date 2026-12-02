FROM ubuntu:24.04 AS build
ARG DEBIAN_FRONTEND=noninteractive
ARG LLAMA_CPP_REF=master
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates cmake build-essential git libcurl4-openssl-dev libssl-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --depth 1 --branch "${LLAMA_CPP_REF}" https://github.com/ggml-org/llama.cpp.git .
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=ON -DLLAMA_OPENSSL=ON && cmake --build build --config Release --target llama-server -j "$(nproc)"

FROM ubuntu:24.04 AS cpu
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl libgomp1 libcurl4 libssl3 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY docker/launcher.sh /usr/local/bin/llama-launcher
RUN sed -i 's/\r$//' /usr/local/bin/llama-launcher && chmod +x /usr/local/bin/llama-launcher && mkdir -p /models/manual /models/downloaded/llama.cpp /models/downloaded/huggingface
ENV LLAMA_MODELS_DIR=/models/manual LLAMA_CACHE=/models/downloaded/llama.cpp HF_HOME=/models/downloaded/huggingface LLAMA_HOST=0.0.0.0 LLAMA_PORT=8080 LLAMA_CTX=8192 LLAMA_NGL=0
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/llama-launcher"]

FROM nvidia/cuda:12.6.3-devel-ubuntu22.04 AS cuda-build
ARG DEBIAN_FRONTEND=noninteractive
ARG LLAMA_CPP_REF=master
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates cmake build-essential git libcurl4-openssl-dev libssl-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --depth 1 --branch "${LLAMA_CPP_REF}" https://github.com/ggml-org/llama.cpp.git .
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=ON -DLLAMA_OPENSSL=ON -DGGML_CUDA=ON && cmake --build build --config Release --target llama-server -j "$(nproc)"

FROM nvidia/cuda:12.6.3-runtime-ubuntu22.04 AS cuda
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl libcurl4 libssl3 && rm -rf /var/lib/apt/lists/*
COPY --from=cuda-build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY docker/launcher.sh /usr/local/bin/llama-launcher
RUN sed -i 's/\r$//' /usr/local/bin/llama-launcher && chmod +x /usr/local/bin/llama-launcher && mkdir -p /models/manual /models/downloaded/llama.cpp /models/downloaded/huggingface
ENV LLAMA_MODELS_DIR=/models/manual LLAMA_CACHE=/models/downloaded/llama.cpp HF_HOME=/models/downloaded/huggingface LLAMA_HOST=0.0.0.0 LLAMA_PORT=8080 LLAMA_CTX=8192 LLAMA_NGL=99
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/llama-launcher"]

# These targets reuse upstream prebuilt llama-server binaries. Only the small
# project-specific launcher layer is built locally.
FROM ghcr.io/ggml-org/llama.cpp:server AS cpu-prebuilt
COPY docker/launcher.sh /usr/local/bin/llama-launcher
RUN sed -i 's/\r$//' /usr/local/bin/llama-launcher && chmod +x /usr/local/bin/llama-launcher && mkdir -p /models/manual /models/downloaded/llama.cpp /models/downloaded/huggingface
ENV LLAMA_SERVER_BIN=/app/llama-server LLAMA_MODELS_DIR=/models/manual LLAMA_CACHE=/models/downloaded/llama.cpp HF_HOME=/models/downloaded/huggingface LLAMA_HOST=0.0.0.0 LLAMA_PORT=8080 LLAMA_CTX=8192 LLAMA_NGL=0
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/llama-launcher"]

FROM ghcr.io/ggml-org/llama.cpp:server-cuda AS cuda-prebuilt
COPY docker/launcher.sh /usr/local/bin/llama-launcher
RUN sed -i 's/\r$//' /usr/local/bin/llama-launcher && chmod +x /usr/local/bin/llama-launcher && mkdir -p /models/manual /models/downloaded/llama.cpp /models/downloaded/huggingface
ENV LLAMA_SERVER_BIN=/app/llama-server LLAMA_MODELS_DIR=/models/manual LLAMA_CACHE=/models/downloaded/llama.cpp HF_HOME=/models/downloaded/huggingface LLAMA_HOST=0.0.0.0 LLAMA_PORT=8080 LLAMA_CTX=8192 LLAMA_NGL=99
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/llama-launcher"]
