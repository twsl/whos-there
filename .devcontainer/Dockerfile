# See here for image contents: https://github.com/devcontainers/images/blob/main/src/python/.devcontainer/Dockerfile
# See here for proposed version of container: https://github.com/devcontainers/templates/blob/main/src/python/devcontainer-template.json

# [Choice] Python image variants: 3-trixie, 3.15-trixie, 3.14-trixie, 3.13-trixie, 3-bookworm, 3.15-bookworm, 3.14-bookworm, 3.13-bookworm
ARG VARIANT=3-trixie
FROM mcr.microsoft.com/devcontainers/python:3-${VARIANT}

# Install uv
ENV PATH="/root/.local/bin/:$PATH"
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
# RUN curl -LsSf https://astral.sh/uv/install.sh | sh

RUN echo 'eval "$(uv generate-shell-completion bash)"' >> ~/.bashrc \
    && echo 'eval "$(uvx --generate-shell-completion bash)"' >> ~/.bashrc

RUN mkdir -p /root/.copilot/otel

RUN pip install --upgrade pip
