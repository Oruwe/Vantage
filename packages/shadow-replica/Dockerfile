# Vantage Shadow Replica — Manager-side container
# Build: docker build -t vantage-replica -f packages/shadow-replica/Dockerfile .
# Run:   docker run -p 7475:7475 -v vantage-replica-data:/root/.vantage-replica vantage-replica

FROM python:3.14-slim AS base

# System deps for runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install uv for fast dependency resolution
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

# Copy workspace files for dependency resolution
COPY pyproject.toml uv.lock ./
COPY packages/shadow-replica/pyproject.toml ./packages/shadow-replica/
COPY packages/ghost-daemon/pyproject.toml ./packages/ghost-daemon/
COPY packages/employer-voice/pyproject.toml ./packages/employer-voice/
COPY src/vantage/pyproject.toml ./src/vantage/

# Install dependencies (cached layer)
RUN uv sync --frozen --no-dev --package shadow-replica

# Copy source code
COPY packages/shadow-replica/src ./packages/shadow-replica/src
COPY packages/ghost-daemon/src ./packages/ghost-daemon/src
COPY packages/employer-voice/src ./packages/employer-voice/src
COPY src/vantage ./src/vantage

# Install the package itself
RUN uv pip install --no-deps -e ./packages/shadow-replica

# Create non-root user
RUN useradd -m -u 1000 vantage && \
    mkdir -p /home/vantage/.vantage-replica && \
    chown -R vantage:vantage /home/vantage/.vantage-replica

USER vantage
ENV PATH="/home/vantage/.local/bin:${PATH}"

EXPOSE 7475

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://127.0.0.1:7475/health', timeout=3).raise_for_status()" || exit 1

# Default command
CMD ["uv", "run", "shadow-replica", "serve"]