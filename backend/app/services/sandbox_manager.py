"""Sandbox Manager for DevPilot AI — Day 6.

Executes a pre-validated test command inside a Docker container with
strict security constraints.  The host filesystem is never touched by
the test runner; all execution happens inside an ephemeral container.

Security invariants (all enforced at the container API level, not by
heuristics):
- Non-root execution (uid/gid 65534 — 'nobody').
- Network disabled (network_mode='none').
- No privileged mode.
- All Linux capabilities dropped (cap_drop=['ALL']).
- CPU quota limited to 50 % of one core.
- Memory limited to 512 MiB.
- PID limit: 64 processes.
- Bounded stdout/stderr capture (1 MiB hard limit).
- Read-only root filesystem for the source mount; a tmpfs is added for
  writable temp directories required by some test runners.
- No host environment variables forwarded.
- Container is always removed (auto_remove=True + explicit cleanup in
  finally block) even when an exception occurs.

If Docker is unavailable or the client cannot be initialised,
SandboxUnavailableError is raised immediately so the caller can return
a BLOCKED quality-gate result without attempting host execution.

This module never falls back to host execution.  That would violate the
security model of DevPilot AI.
"""

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from app.agents.test_command_detector import FRAMEWORK_IMAGES
from app.schemas.validation_schema import TestFramework

logger = logging.getLogger(__name__)

# Hard limit on captured output to prevent memory exhaustion.
_MAX_OUTPUT_BYTES: int = 1 * 1024 * 1024  # 1 MiB

# Default execution timeout.
_DEFAULT_TIMEOUT_SECONDS: int = 120


class SandboxUnavailableError(Exception):
    """Raised when Docker is unavailable or sandbox constraints cannot be enforced.

    The caller MUST treat this as a BLOCKED result.  It must never fall back
    to host execution.
    """


@dataclass
class SandboxResult:
    """Structured result returned after container execution."""

    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool
    docker_image: str = ""


class SandboxManager:
    """Wraps the Docker Python SDK to run test commands in isolated containers.

    Usage::

        manager = SandboxManager()          # raises SandboxUnavailableError if Docker down
        result = manager.run(
            workspace_path=Path("/path/to/execution/workspace"),
            command=["pytest", "--tb=short", "-v", "--no-header"],
            framework=TestFramework.PYTEST,
        )

    The caller is responsible for ensuring *command* came from the allowlist in
    test_command_detector.ALLOWED_COMMANDS and was not constructed from
    repository or user data.
    """

    def __init__(self) -> None:
        """Attempt to connect to the Docker daemon.

        Raises:
            SandboxUnavailableError: If Docker is not running or not installed.
        """
        try:
            import docker  # type: ignore[import]

            self._docker = docker.from_env()
            self._docker.ping()
            logger.info("SandboxManager: Docker daemon reachable.")
        except ImportError:
            raise SandboxUnavailableError(
                "The 'docker' Python package is not installed. "
                "Add docker>=7.0.0 to requirements.txt."
            )
        except Exception as exc:
            raise SandboxUnavailableError(
                f"Docker daemon is unreachable: {exc}. "
                "Ensure Docker Desktop (Windows) or dockerd (Linux) is running."
            ) from exc

    def run(
        self,
        workspace_path: Path,
        command: List[str],
        framework: TestFramework,
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
    ) -> SandboxResult:
        """Run *command* inside a Docker container with security constraints.

        Args:
            workspace_path: Absolute host path of the execution workspace that
                            contains the source files to test.
            command:        Pre-validated command list from ALLOWED_COMMANDS.
                            Must NOT be constructed from repository or user data.
            framework:      Detected test framework — used to select the Docker image.
            timeout_seconds: Maximum wall-clock seconds before the container is killed.

        Returns:
            SandboxResult with exit_code, stdout, stderr, duration, timed_out flag.

        Raises:
            SandboxUnavailableError: If Docker fails to create or start the container,
                                     or if security constraints cannot be applied.
        """
        import docker  # type: ignore[import]
        import docker.errors  # type: ignore[import]

        image = FRAMEWORK_IMAGES.get(framework, "python:3.11.9-slim")
        if not image:
            image = "python:3.11.9-slim"

        if not workspace_path.is_dir():
            raise SandboxUnavailableError(
                f"Workspace path '{workspace_path}' does not exist or is not a directory."
            )

        # Resolve to absolute path and ensure it is within allowed bounds
        workspace_abs = str(workspace_path.resolve())

        # Security invariant: Never allow mounting Docker sockets or sensitive system roots
        lower_path = workspace_abs.lower()
        if "docker.sock" in lower_path or "docker_engine" in lower_path or lower_path in ("/", "c:\\", "c:/"):
            raise SandboxUnavailableError(
                f"Security violation: path '{workspace_abs}' cannot be mounted into container."
            )

        logger.info(
            "SandboxManager: running %s in image '%s' (timeout=%ds, workspace='%s').",
            command,
            image,
            timeout_seconds,
            workspace_abs,
        )

        # Pull the image if not present (raises if pull fails)
        try:
            self._docker.images.get(image)
        except docker.errors.ImageNotFound:
            logger.info("SandboxManager: pulling image '%s'...", image)
            try:
                self._docker.images.pull(image)
            except Exception as exc:
                raise SandboxUnavailableError(
                    f"Failed to pull Docker image '{image}': {exc}"
                ) from exc

        container = None
        start_time = time.monotonic()
        timed_out = False

        try:
            # Build container config with security constraints
            container_kwargs = {
                "image": image,
                "command": command,
                "detach": True,
                "network_disabled": True,          # no network
                "user": "65534:65534",             # nobody:nogroup — non-root
                "read_only": True,                 # read-only root FS
                "cap_drop": ["ALL"],               # drop all capabilities
                "security_opt": ["no-new-privileges:true"],  # prevent privilege escalation
                "privileged": False,
                "mem_limit": "512m",               # 512 MiB memory cap
                "cpu_quota": 50_000,               # 50 % of one CPU
                "pids_limit": 64,                  # max 64 processes
                "environment": {},                 # NO host env vars
                "volumes": {
                    workspace_abs: {
                        "bind": "/workspace",
                        "mode": "ro",              # read-only mount
                    }
                },
                "working_dir": "/workspace",
                # Writable tmpfs for pytest cache, npm cache, etc.
                "tmpfs": {
                    "/tmp": "size=64m,exec",
                    "/.pytest_cache": "size=16m",
                    "/root/.cache": "size=16m",
                },
                "auto_remove": False,              # we clean up manually
            }

            container = self._docker.containers.run(**container_kwargs)

            # Wait for completion with timeout
            try:
                result = container.wait(timeout=timeout_seconds)
                exit_code = result.get("StatusCode", 1)
            except Exception:
                # Timeout or Docker error — kill the container
                timed_out = True
                exit_code = -1
                try:
                    container.kill()
                except Exception:
                    pass

            duration = time.monotonic() - start_time

            # Capture output (bounded)
            try:
                raw_stdout = container.logs(stdout=True, stderr=False)
                raw_stderr = container.logs(stdout=False, stderr=True)
            except Exception:
                raw_stdout = b""
                raw_stderr = b""

            stdout = self._decode_bounded(raw_stdout)
            stderr = self._decode_bounded(raw_stderr)

            if timed_out:
                stderr = f"[SANDBOX TIMEOUT after {timeout_seconds}s]\n" + stderr

            logger.info(
                "SandboxManager: container finished — exit_code=%d, timed_out=%s, duration=%.2fs.",
                exit_code,
                timed_out,
                duration,
            )

            return SandboxResult(
                exit_code=exit_code,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=round(duration, 3),
                timed_out=timed_out,
                docker_image=image,
            )

        except docker.errors.DockerException as exc:
            raise SandboxUnavailableError(
                f"Docker container error: {exc}"
            ) from exc
        except SandboxUnavailableError:
            raise
        except Exception as exc:
            raise SandboxUnavailableError(
                f"Unexpected sandbox error: {exc}"
            ) from exc
        finally:
            # Always clean up the container, even on exception
            if container is not None:
                try:
                    container.remove(force=True)
                    logger.debug("SandboxManager: container removed.")
                except Exception as cleanup_exc:
                    logger.warning(
                        "SandboxManager: failed to remove container: %s", cleanup_exc
                    )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _decode_bounded(raw: bytes) -> str:
        """Decode raw bytes, truncating to _MAX_OUTPUT_BYTES if necessary."""
        if len(raw) > _MAX_OUTPUT_BYTES:
            raw = raw[:_MAX_OUTPUT_BYTES]
            suffix = b"\n[OUTPUT TRUNCATED]\n"
            raw = raw + suffix
        return raw.decode("utf-8", errors="replace")

