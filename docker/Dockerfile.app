# Self-contained agent image (for release / GHCR).
# Build with --build-arg BASE_IMAGE=<registry>/d4j-runner:2.0.
ARG BASE_IMAGE=d4j-runner:2.0
FROM $BASE_IMAGE

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY skills ./skills
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

ENTRYPOINT ["java-agent"]
