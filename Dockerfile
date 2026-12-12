FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 HF_HOME=/app/.cache/huggingface OMP_NUM_THREADS=2
RUN apt-get update && apt-get install -y --no-install-recommends espeak-ng libsndfile1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-voice.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && pip install --no-cache-dir -r requirements-voice.txt
COPY app app
COPY fixtures fixtures
COPY playbooks playbooks
RUN useradd --create-home --uid 10001 demo && chown -R demo:demo /app
USER demo
RUN python -c 'from app import speech; speech.warm()'
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
