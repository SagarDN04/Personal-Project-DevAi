# Hardened Offline Node.js Test Runner Image for DevPilot AI SandboxManager
# Base image pinned to verified node:20.15.0-slim SHA-256 digest (linux/amd64)
FROM node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0

USER root

WORKDIR /opt/devpilot-node

COPY node/package.json node/package-lock.json /opt/devpilot-node/

# Reproducible build-time installation of pinned Jest + Vitest + TypeScript dependencies.
# Runtime sandbox execution runs with network_disabled=True and read_only=True.
RUN npm ci --no-audit --no-fund \
    && rm -rf /opt/devpilot-node/node_modules/.vite /opt/devpilot-node/node_modules/.cache /root/.npm /tmp/.npm \
    && ln -s /opt/devpilot-node/node_modules /node_modules \
    && ln -s /tmp/.vite /opt/devpilot-node/node_modules/.vite \
    && ln -s /tmp/.node-cache /opt/devpilot-node/node_modules/.cache \
    && chmod -R a+rX /opt/devpilot-node \
    && mkdir -p /workspace /.cache \
    && chmod 0755 /workspace \
    && chmod 1777 /.cache

ENV CI=true \
    npm_config_offline=true \
    HOME=/tmp \
    NPM_CONFIG_CACHE=/tmp/.npm \
    XDG_CACHE_HOME=/tmp/.cache \
    NODE_PATH=/opt/devpilot-node/node_modules \
    PATH="/opt/devpilot-node/node_modules/.bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

WORKDIR /workspace

# Default non-root execution (also enforced explicitly via Docker API in SandboxManager)
USER 65534:65534
