FROM denoland/deno:bin AS deno

FROM python:3.12-slim

# "gpu" adds the CUDA libraries (see docker-compose.gpu.yml); "openai" adds openai-whisper.
ARG EXTRAS=""

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STORAGE_DIR=/data \
    HF_HOME=/models/huggingface \
    XDG_CACHE_HOME=/models

# yt-dlp needs a JavaScript runtime for some sites.
COPY --from=deno /deno /usr/local/bin/deno

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY transcriber ./transcriber
RUN pip install ".${EXTRAS:+[$EXTRAS]}" \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data /models \
    && chown app:app /data /models

USER app
VOLUME ["/data", "/models"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"]
CMD ["transcriber", "--host", "0.0.0.0", "--no-browser"]
