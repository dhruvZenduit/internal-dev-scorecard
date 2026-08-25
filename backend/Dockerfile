# Build context is the REPOSITORY ROOT, not backend/ — the frontend lives in the
# root, so the image needs both trees:
#   docker build -f backend/Dockerfile .
# docker-compose.yml already sets context: . and dockerfile: backend/Dockerfile.

# ---- stage 1: build the root frontend --------------------------------------
FROM node:22-bookworm-slim AS frontend
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install
COPY index.html vite.config.js ./
COPY src ./src
RUN npm run build

# ---- stage 2: python dependencies into a virtualenv ------------------------
FROM python:3.12-slim-bookworm AS deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app/backend
# cryptography (via the webauthn package) ships manylinux wheels, so no compiler
# toolchain is needed here. Keep it that way: adding a source build to this stage
# is what turns a 40-second image into a 6-minute one.
COPY backend/pyproject.toml ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install \
        "fastapi>=0.115" \
        "uvicorn[standard]>=0.32" \
        "python-dotenv>=1.0" \
        "anthropic>=0.69" \
        "webauthn>=2.5"

# ---- stage 3: runtime ------------------------------------------------------
FROM python:3.12-slim-bookworm AS runtime
ENV APP_ENV=production \
    SERVE_STATIC=true \
    PORT=4000 \
    DB_FILE=/data/devscope.sqlite \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/backend \
    PATH="/opt/venv/bin:$PATH"
WORKDIR /app

COPY --from=deps /opt/venv /opt/venv
COPY backend/app ./backend/app
COPY backend/seed.py ./backend/seed.py
# Shipped so the container itself can prove it reaches Ollama on the host:
#   docker compose exec devscope python check_ollama.py
COPY backend/check_ollama.py ./backend/check_ollama.py
COPY backend/pyproject.toml ./backend/pyproject.toml
COPY backend/standards ./backend/standards
COPY --from=frontend /app/dist ./dist

# The SQLite file lives on a mounted volume so it survives image rebuilds and
# can be backed up by copying one file.
RUN useradd --create-home --uid 10001 devscope \
    && mkdir -p /data \
    && chown -R devscope:devscope /data /app
USER devscope
VOLUME ["/data"]
EXPOSE 4000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import os,urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','4000')+'/api/health', timeout=4).status==200 else 1)"

WORKDIR /app/backend
CMD ["python", "-m", "app.main"]
