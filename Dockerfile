FROM node:24-bookworm-slim AS dashboard
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS runtime
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core fonts-dejavu-extra && apt-get clean
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY src/ src/
RUN uv sync --frozen --no-dev && useradd --uid 10001 --create-home app
COPY --from=dashboard /build/dist frontend/dist/
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000 8088
CMD ["financial-web"]

FROM runtime AS agent
CMD ["financial-agent"]
