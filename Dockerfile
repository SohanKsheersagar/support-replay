FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 SUPPORT_REPLAY_TTS=browser
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY fixtures fixtures
COPY playbooks playbooks
RUN useradd --create-home --uid 10001 demo && chown -R demo:demo /app
USER demo
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
