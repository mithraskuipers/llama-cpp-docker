FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/rag-data/model-cache

ARG RAG_TORCH_INDEX=https://download.pytorch.org/whl/cpu

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir --disable-pip-version-check \
    --index-url ${RAG_TORCH_INDEX} torch \
    && python -m pip install --no-cache-dir --disable-pip-version-check \
    "numpy>=2.0" sentence-transformers chromadb rank-bm25 markdown-it-py \
    pypdf tiktoken tqdm PyYAML Pillow "mcp<2"

WORKDIR /opt/rag
COPY app/rag_pipeline.py /opt/rag/rag_pipeline.py

CMD ["python", "/opt/rag/rag_pipeline.py", "--help"]
