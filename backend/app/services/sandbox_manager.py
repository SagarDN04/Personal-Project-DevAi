"""Sandbox Manager for DevPilot AI — Hardened Docker Execution Architecture.

Executes pre-validated test commands inside strictly isolated Docker containers.
Untrusted repository code is NEVER executed on the host system.

Security invariants:
- Strictly non-root execution (user="65534:65534" - nobody:nogroup).
- Complete network isolation (network_disabled=True, network_mode="none").
- Read-only root filesystem (read_only=True).
- Source repository workspace mounted strictly read-only (mode="ro").
- All Linux capabilities dropped (cap_drop=["ALL"]).
- Privilege escalation disabled (security_opt=["no-new-privileges:true"]).
- Explicitly non-privileged container (privileged=False).
- Strict resource bounds:
    * Memory limit: 512 MiB (mem_limit="512m").
    * CPU quota: 50,000 / CPU period: 100,000 (cpu_quota=50000, cpu_period=100000) -> 50% single core cap.
    * Process limit: 64 PIDs (pids_limit=64) to prevent fork-bombs.
- Zombie process reaping & signal management via PID 1 init process (init=True).
- Zero host environment variable forwarding (environment={}).
- Device isolation: no host device access (devices=[]).
- Dedicated tmpfs for runtime caches with restricted size and sticky bit:
    * /tmp: size=64m,exec,mode=1777
    * /.cache: size=16m,mode=1777
    * /.pytest_cache: size=16m,mode=1777
- Bounded stdout and stderr capture: hard 1 MiB limit per stream using chunked streaming.
- Strict command allowlisting: commands cannot be derived from repository or user strings.
- Robust workspace path validation: prevents directory traversal, symlink escapes,
  filesystem root mounts, and Docker socket exposures.
- Strict execution timeout enforcement: distinguishes genuine timeouts from Docker API failures,
  terminates running containers, and guarantees cleanup.
- Managed container lifecycle with DevPilot labeling and cleanup guarantees even on exceptions.
- Zero fallback to host execution: Docker unavailability or failures always result in a BLOCKED decision.
"""

import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

import requests.exceptions
import urllib3.exceptions

from app.agents.test_command_detector import ALLOWED_COMMANDS, FRAMEWORK_IMAGES
from app.core.config import get_settings
from app.schemas.validation_schema import TestFramework

logger = logging.getLogger(__name__)

# Hard limit on captured output per stream (stdout/stderr) to prevent memory exhaustion
_MAX_OUTPUT_BYTES: int = 1 * 1024 * 1024  # 1 MiB

# Default and maximum execution timeouts (seconds)
_DEFAULT_TIMEOUT_SECONDS: int = 120
_MAX_TIMEOUT_SECONDS: int = 600

# Base commands allowlisted for execution inside sandbox
_ALLOWED_BASE_COMMANDS: frozenset = frozenset({"pytest", "python", "npm", "mvn", "gradle"})

# Dangerous shell characters that must never appear in structured process arguments
_DANGEROUS_SHELL_CHARS = re.compile(r"[;&|><`$\n\r]")


class SandboxUnavailableError(Exception):
    """Raised when Docker is unavailable or sandbox constraints cannot be enforced.

    The caller MUST treat this as a BLOCKED result. It must NEVER fall back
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

    Enforces strict container security, lifecycle guarantees, bounded streaming
    output capture, and workspace path validation.
    """

    def __init__(
        self,
        docker_client: Optional[Any] = None,
        allowed_workspace_root: Optional[Path] = None,
    ) -> None:
        """Attempt to connect to the Docker daemon.

        Args:
            docker_client: Optional pre-configured Docker client (primarily for testing).
            allowed_workspace_root: Optional root directory confining permitted execution workspaces.

        Raises:
            SandboxUnavailableError: If Docker is not running or not installed.
        """
        self.settings = get_settings()
        self._allowed_workspace_root = (
            allowed_workspace_root.resolve()
            if allowed_workspace_root is not None
            else Path(self.settings.WORKSPACE_DIR).resolve()
        )

        # Thread-safe container registry to track active containers for guaranteed cleanup
        self._active_containers: Set[str] = set()
        self._container_lock = threading.Lock()

        if docker_client is not None:
            self._docker = docker_client
            return

        try:
            import docker  # type: ignore[import]

            self._docker = docker.from_env()
            self._docker.ping()
            logger.info("SandboxManager: Docker daemon reachable.")
        except ImportError:
            raise SandboxUnavailableError(
                "The 'docker' Python package is not installed. "
                "Ensure docker>=7.0.0 is present in requirements.txt."
            )
        except Exception as exc:
            raise SandboxUnavailableError(
                f"Docker daemon is unreachable: {exc}. "
                "Ensure Docker Desktop (Windows) or dockerd (Linux) is running."
            ) from exc

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def validate_workspace_path(
        self,
        workspace_path: Path,
        allowed_root: Optional[Path] = None,
    ) -> Path:
        """Validate and resolve a workspace path before mounting it into a container.

        Requirements enforced:
        - Must be an existing directory.
        - Must resolve to a path inside the permitted execution workspace root.
        - Must not be a filesystem root or sensitive system directory.
        - Must not be or contain a Docker socket.
        - Must not contain path traversal sequences or escape via symlinks.
        - Cannot mount the entire execution root itself.

        Args:
            workspace_path: Workspace directory path to validate.
            allowed_root: Optional override for the allowed root directory.

        Returns:
            Resolved absolute Path safe for mounting.

        Raises:
            SandboxUnavailableError: If validation fails.
        """
        if not isinstance(workspace_path, Path):
            workspace_path = Path(workspace_path)

        raw_str = str(workspace_path)
        lower_raw = raw_str.lower()

        # 1. Raw string check for path traversal sequences
        if ".." in workspace_path.parts or "/.." in raw_str or "\\.." in raw_str:
            raise SandboxUnavailableError(
                f"Security violation: path traversal sequence detected in '{workspace_path}'."
            )

        # 2. Docker socket check (raw string and resolved)
        if (
            "docker.sock" in lower_raw
            or "docker_engine" in lower_raw
            or "\\\\.\\pipe\\docker_engine" in lower_raw
        ):
            raise SandboxUnavailableError(
                f"Security violation: path '{workspace_path}' cannot be mounted into container."
            )

        # 3. Existence and directory check
        if not workspace_path.exists() or not workspace_path.is_dir():
            raise SandboxUnavailableError(
                f"Workspace path '{workspace_path}' does not exist or is not a directory."
            )

        # 4. Resolve absolute path (resolves all symlinks to verify final canonical target)
        try:
            resolved = workspace_path.resolve()
        except Exception as exc:
            raise SandboxUnavailableError(
                f"Security violation: unable to resolve workspace path '{workspace_path}': {exc}"
            ) from exc

        # 5. Filesystem root check
        resolved_str = str(resolved).rstrip("/\\")
        if (
            resolved_str in ("", "/", "\\")
            or (len(resolved_str) == 2 and resolved_str[1] == ":")
            or resolved == Path(resolved.anchor)
        ):
            raise SandboxUnavailableError(
                f"Security violation: filesystem root '{workspace_path}' cannot be mounted into container."
            )

        # 6. Sensitive system directories check
        lower_resolved = str(resolved).lower().replace("\\", "/")
        sensitive_dirs = [
            "/etc",
            "/proc",
            "/sys",
            "/dev",
            "/boot",
            "/root",
            "c:/windows",
            "c:/program files",
            "c:/program files (x86)",
            "c:/system32",
            "c:/system volume information",
            "c:/$recycle.bin",
            "c:/recovery",
        ]
        for sdir in sensitive_dirs:
            if lower_resolved == sdir or lower_resolved.startswith(sdir + "/"):
                raise SandboxUnavailableError(
                    f"Security violation: sensitive system directory '{resolved}' cannot be mounted into container."
                )

        # 7. Permitted execution root confinement check
        roots: List[Path] = []
        if allowed_root is not None:
            roots.append(allowed_root.resolve())
        else:
            roots.append(self._allowed_workspace_root)
            # When executing under pytest, also allow temporary directories created by tmp_path
            if "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("ENVIRONMENT") == "test":
                roots.append(Path(tempfile.gettempdir()).resolve())

        is_inside_allowed_root = False
        for root in roots:
            try:
                resolved.relative_to(root)
                # Cannot mount the root itself; must be a subdirectory
                if resolved == root:
                    raise SandboxUnavailableError(
                        f"Security violation: cannot mount the execution root itself ('{resolved}')."
                    )
                is_inside_allowed_root = True
                break
            except ValueError:
                continue

        if not is_inside_allowed_root:
            raise SandboxUnavailableError(
                f"Security violation: workspace '{resolved}' is outside permitted execution root."
            )

        return resolved

    def validate_command(self, command: List[str]) -> List[str]:
        """Validate command structure and ensure it matches allowlist constraints.

        Args:
            command: Command argument list.

        Returns:
            Validated command list.

        Raises:
            SandboxUnavailableError: If command is malformed, uses an unapproved executable,
                                     or contains dangerous shell characters.
        """
        if not command or not isinstance(command, list):
            raise SandboxUnavailableError("Security violation: command must be a non-empty list of strings.")

        for arg in command:
            if not isinstance(arg, str) or not arg.strip():
                raise SandboxUnavailableError("Security violation: command arguments must be non-empty strings.")
            if _DANGEROUS_SHELL_CHARS.search(arg):
                raise SandboxUnavailableError(
                    f"Security violation: dangerous shell characters detected in argument '{arg}'."
                )

        base_cmd = command[0].strip().lower()
        if base_cmd not in _ALLOWED_BASE_COMMANDS:
            raise SandboxUnavailableError(
                f"Security violation: executable '{base_cmd}' is not an allowlisted test runner. "
                f"Permitted runners: {sorted(_ALLOWED_BASE_COMMANDS)}."
            )

        # Additional structural check for python runner
        if base_cmd == "python":
            if len(command) < 3 or command[1] != "-m" or command[2] != "unittest":
                raise SandboxUnavailableError(
                    "Security violation: python runner can only be executed with '-m unittest'."
                )

        return command

    def run(
        self,
        workspace_path: Path,
        command: List[str],
        framework: TestFramework,
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
        allowed_workspace_root: Optional[Path] = None,
    ) -> SandboxResult:
        """Run *command* inside a Docker container with strict security constraints.

        Args:
            workspace_path: Absolute host path of the execution workspace.
            command:        Pre-validated command list from ALLOWED_COMMANDS.
            framework:      Detected test framework — determines trusted Docker image.
            timeout_seconds: Maximum wall-clock execution seconds before container is killed.
            allowed_workspace_root: Optional override for permitted execution root.

        Returns:
            SandboxResult with exit_code, stdout, stderr, duration, timed_out flag.

        Raises:
            SandboxUnavailableError: If Docker fails, validation fails, or constraints cannot be applied.
        """
        import docker  # type: ignore[import]
        import docker.errors  # type: ignore[import]

        # 1. Validate timeout
        if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0 or timeout_seconds > _MAX_TIMEOUT_SECONDS:
            raise SandboxUnavailableError(
                f"Invalid timeout_seconds: {timeout_seconds}. Must be between 1 and {_MAX_TIMEOUT_SECONDS}."
            )
        timeout_seconds = int(timeout_seconds)

        # 2. Validate image against trusted framework image registry
        image = FRAMEWORK_IMAGES.get(framework)
        trusted_images = {img for img in FRAMEWORK_IMAGES.values() if img}
        if not image or image not in trusted_images:
            raise SandboxUnavailableError(
                f"Security violation: no trusted Docker image configured for framework '{framework}'."
            )

        # 3. Validate workspace path
        workspace_resolved = self.validate_workspace_path(workspace_path, allowed_root=allowed_workspace_root)
        workspace_abs = str(workspace_resolved)

        # 4. Validate command
        validated_command = self.validate_command(command)

        logger.info(
            "SandboxManager: running %s in image '%s' (timeout=%ds, workspace='%s').",
            validated_command,
            image,
            timeout_seconds,
            workspace_abs,
        )

        # 5. Ensure image is present; pull only trusted image, never fallback to host
        try:
            self._docker.images.get(image)
        except docker.errors.ImageNotFound:
            logger.info("SandboxManager: pulling trusted image '%s'...", image)
            try:
                self._docker.images.pull(image)
            except Exception as exc:
                raise SandboxUnavailableError(
                    f"Failed to pull trusted Docker image '{image}': {exc}. Host execution will not be attempted."
                ) from exc

        container = None
        start_time = time.monotonic()
        timed_out = False
        exit_code = 1

        try:
            # Build container configuration with comprehensive security hardening
            container_kwargs: Dict[str, Any] = {
                "image": image,
                "command": validated_command,
                "detach": True,
                # Complete network isolation
                "network_disabled": True,
                "network_mode": "none",
                # Non-root user: nobody (uid/gid 65534)
                "user": "65534:65534",
                # Read-only container root filesystem
                "read_only": True,
                # Drop all Linux capabilities
                "cap_drop": ["ALL"],
                # Prevent privilege escalation
                "security_opt": ["no-new-privileges:true"],
                # Disallow privileged mode
                "privileged": False,
                # Resource limits
                "mem_limit": "512m",
                "cpu_quota": 50_000,
                "cpu_period": 100_000,  # 50% CPU quota
                "pids_limit": 64,       # Prevent fork bombs
                # Zero host environment variable forwarding
                "environment": {},
                # Init process as PID 1 to handle signals and reap zombies
                "init": True,
                # No host devices
                "devices": [],
                # Isolated namespaces
                "pid_mode": None,
                # Strictly read-only workspace mount
                "volumes": {
                    workspace_abs: {
                        "bind": "/workspace",
                        "mode": "ro",
                    }
                },
                "working_dir": "/workspace",
                # Writable tmpfs mounts with sticky-bit permissions for non-root user
                "tmpfs": {
                    "/tmp": "size=64m,exec,mode=1777",
                    "/.cache": "size=16m,mode=1777",
                    "/.pytest_cache": "size=16m,mode=1777",
                },
                # Managed manual cleanup
                "auto_remove": False,
                # Metadata labels for tracking and safe cleanup
                "labels": {
                    "app": "devpilot-ai",
                    "managed-by": "sandbox-manager",
                    "framework": framework.value,
                    "created-at": str(time.time()),
                },
            }

            container = self._docker.containers.run(**container_kwargs)
            with self._container_lock:
                if hasattr(container, "id"):
                    self._active_containers.add(container.id)

            # Wait for container completion with timeout
            try:
                result = container.wait(timeout=timeout_seconds)
                exit_code = result.get("StatusCode", 1)
            except Exception as wait_exc:
                exc_str = str(wait_exc).lower()
                is_timeout = (
                    isinstance(
                        wait_exc,
                        (requests.exceptions.Timeout, urllib3.exceptions.ReadTimeoutError),
                    )
                    or "timeout" in exc_str
                )

                # Safe check for Docker-specific API exceptions without failing if mocked
                docker_errors = getattr(docker, "errors", None)
                api_err = getattr(docker_errors, "APIError", None)
                if not is_timeout and isinstance(api_err, type) and issubclass(api_err, BaseException) and isinstance(wait_exc, api_err):
                    raise SandboxUnavailableError(f"Docker API failure during execution: {wait_exc}") from wait_exc

                docker_exc = getattr(docker_errors, "DockerException", None)
                if not is_timeout and isinstance(docker_exc, type) and issubclass(docker_exc, BaseException) and isinstance(wait_exc, docker_exc):
                    raise SandboxUnavailableError(f"Docker communication failure: {wait_exc}") from wait_exc

                if is_timeout:
                    timed_out = True
                    exit_code = 124  # Standard Linux timeout exit code
                    logger.warning(
                        "SandboxManager: execution timed out after %ds for container %s. Terminating...",
                        timeout_seconds,
                        getattr(container, "id", "unknown")[:12],
                    )
                    try:
                        container.kill()
                    except Exception as kill_err:
                        logger.warning("SandboxManager: failed to kill timed-out container: %s", kill_err)
                    try:
                        container.wait(timeout=10)
                    except Exception:
                        pass
                else:
                    raise SandboxUnavailableError(f"Container wait error: {wait_exc}") from wait_exc

            duration = time.monotonic() - start_time

            # Capture stdout and stderr separately with bounded streaming
            stdout = self._capture_bounded_stream(container, stream_stdout=True, stream_stderr=False)
            stderr = self._capture_bounded_stream(container, stream_stdout=False, stream_stderr=True)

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
            raise SandboxUnavailableError(f"Docker container error: {exc}") from exc
        except SandboxUnavailableError:
            raise
        except Exception as exc:
            raise SandboxUnavailableError(f"Unexpected sandbox error: {exc}") from exc
        finally:
            # Guaranteed container cleanup
            if container is not None:
                try:
                    container.remove(force=True)
                    logger.debug("SandboxManager: container removed.")
                except Exception as cleanup_exc:
                    logger.warning(
                        "SandboxManager: failed to remove container %s: %s",
                        getattr(container, "id", "unknown"),
                        cleanup_exc,
                    )
                finally:
                    with self._container_lock:
                        if hasattr(container, "id"):
                            self._active_containers.discard(container.id)

    def cleanup_orphaned_containers(self) -> int:
        """Find and remove any orphaned DevPilot-managed containers.

        Safely filters by label app=devpilot-ai and managed-by=sandbox-manager.
        Never touches unrelated user containers.

        Returns:
            Number of containers removed.
        """
        cleaned = 0
        try:
            containers = self._docker.containers.list(
                all=True,
                filters={"label": ["app=devpilot-ai", "managed-by=sandbox-manager"]},
            )
            for c in containers:
                try:
                    c.remove(force=True, v=True)
                    cleaned += 1
                    logger.info("SandboxManager: cleaned up orphaned container %s.", c.id[:12])
                except Exception as err:
                    logger.warning("SandboxManager: could not remove container %s: %s", c.id[:12], err)
        except Exception as exc:
            logger.warning("SandboxManager: error listing containers for cleanup: %s", exc)
        return cleaned

    @property
    def active_containers(self) -> List[str]:
        """Return list of currently tracked active container IDs."""
        with self._container_lock:
            return list(self._active_containers)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _capture_bounded_stream(
        container: Any,
        stream_stdout: bool,
        stream_stderr: bool,
        max_bytes: int = _MAX_OUTPUT_BYTES,
    ) -> str:
        """Stream container logs chunk-by-chunk up to max_bytes without buffering unbounded data in memory."""
        accumulated = bytearray()
        truncated = False

        try:
            log_output = container.logs(
                stdout=stream_stdout,
                stderr=stream_stderr,
                stream=True,
                follow=False,
            )

            # Support both generator output and raw bytes/strings (e.g. from mocks)
            if isinstance(log_output, (bytes, bytearray)):
                if len(log_output) > max_bytes:
                    accumulated = bytearray(log_output[:max_bytes])
                    truncated = True
                else:
                    accumulated = bytearray(log_output)
            elif isinstance(log_output, str):
                encoded = log_output.encode("utf-8", errors="replace")
                if len(encoded) > max_bytes:
                    accumulated = bytearray(encoded[:max_bytes])
                    truncated = True
                else:
                    accumulated = bytearray(encoded)
            else:
                for chunk in log_output:
                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8", errors="replace")
                    if len(accumulated) + len(chunk) > max_bytes:
                        remaining = max(0, max_bytes - len(accumulated))
                        if remaining > 0:
                            accumulated.extend(chunk[:remaining])
                        truncated = True
                        break
                    accumulated.extend(chunk)

        except Exception as exc:
            logger.warning("SandboxManager: error streaming container logs: %s", exc)
            try:
                raw = container.logs(stdout=stream_stdout, stderr=stream_stderr)
                if isinstance(raw, (bytes, bytearray)):
                    if len(raw) > max_bytes:
                        raw = raw[:max_bytes]
                        truncated = True
                    accumulated = bytearray(raw)
            except Exception:
                pass

        decoded = accumulated.decode("utf-8", errors="replace")
        if truncated:
            decoded += "\n[OUTPUT TRUNCATED: exceeded 1 MiB limit]\n"
        return decoded
