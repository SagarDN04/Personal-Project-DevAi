# Hardened Python Test Runner Image for DevPilot AI SandboxManager
# Base image pinned to local verified python:3.11.9-slim SHA-256 digest (linux/amd64)
FROM python:3.11.9-slim@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317

# Prevent Python bytecode writes into read-only /workspace mount,
# flush logs immediately, and point HOME at writable tmpfs /tmp.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install exact pinned pytest version used by DevPilot AI (matching backend environment)
RUN pip install --no-cache-dir pytest==9.2.0 \
    && chmod -R a+rX /usr/local/lib/python3.11/site-packages /usr/local/bin/pytest \
    && mkdir -p /workspace /.cache /.pytest_cache \
    && chmod 0755 /workspace \
    && chmod 1777 /.cache /.pytest_cache

WORKDIR /workspace

# Default non-root execution (also enforced explicitly via Docker API in SandboxManager)
USER 65534:65534
