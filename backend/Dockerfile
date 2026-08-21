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

# ---- stage 2: compile the TypeScript backend -------------------------------
FROM node:22-bookworm-slim AS backend-build
WORKDIR /app/backend
# better-sqlite3 builds a native addon, so the toolchain is needed even here:
# npm install runs its install script before tsc ever starts.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 make g++ \
    && rm -rf /var/lib/apt/lists/*
COPY backend/package.json backend/package-lock.json* ./
RUN npm install
COPY backend/tsconfig.json ./
COPY backend/scripts ./scripts
COPY backend/src ./src
RUN npm run build

# ---- stage 3: production dependencies only ---------------------------------
FROM node:22-bookworm-slim AS backend-deps
WORKDIR /app/backend
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 make g++ \
    && rm -rf /var/lib/apt/lists/*
COPY backend/package.json backend/package-lock.json* ./
RUN npm install --omit=dev

# ---- stage 4: runtime ------------------------------------------------------
FROM node:22-bookworm-slim AS runtime
ENV NODE_ENV=production \
    SERVE_STATIC=true \
    PORT=4000 \
    DB_FILE=/data/devscope.sqlite
WORKDIR /app

# Runtime carries compiled JavaScript only — no TypeScript, no tsc, no tsx.
COPY --from=backend-deps /app/backend/node_modules ./backend/node_modules
COPY --from=backend-build /app/backend/dist ./backend/dist
COPY backend/package.json ./backend/package.json
COPY backend/standards ./backend/standards
COPY --from=frontend /app/dist ./dist

# The SQLite file lives on a mounted volume so it survives image rebuilds and
# can be backed up by copying one file.
RUN mkdir -p /data && chown -R node:node /data /app
USER node
VOLUME ["/data"]
EXPOSE 4000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||4000)+'/api/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "backend/dist/app.js"]
