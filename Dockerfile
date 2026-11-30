# Runs the agent in a container, so shell commands it executes cannot touch your host.
# Build:  docker build -t ai-code-agent .
# Run:    docker run --rm -it --env-file .env -v "$PWD:/workspace" ai-code-agent
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# git is useful for the agent's shell tool
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# non-root user: the agent never runs as root inside the container
RUN useradd --create-home agent
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

USER agent
WORKDIR /workspace
ENTRYPOINT ["python", "/app/main.py"]
