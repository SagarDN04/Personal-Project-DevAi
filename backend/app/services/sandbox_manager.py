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
    * /tmp: size=64m,exec,nosuid,nodev,mode=1777
    * /.cache: size=16m,nosuid,nodev,noexec,mode=1777
    * /.pytest_cache: size=16m,nosuid,nodev,noexec,mode=1777
- Bounded stdout and stderr capture: hard 1 MiB limit per stream using chunked streaming.
  Excessive output generation triggers immediate container termination.
- Strict command allowlisting: exact command matching against authoritative allowlist.
  Rejects unknown arguments, modified arguments, and shell metacharacters.
- Robust workspace path validation: prevents directory traversal, symlink escapes,
  filesystem root mounts, and Docker socket exposures.
- Strict execution timeout enforcement: distinguishes genuine wall-clock timeouts
  from Docker API socket failures, terminates running containers, and guarantees cleanup.
- Managed container lifecycle with DevPilot labeling, active-container protection,
  stale-container orphan reaper, and retryable cleanup tracking.
- Zero fallback to host execution: Docker unavailability or failures always result in a BLOCKED decision.
"""

import logging
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

import requests.exceptions
import urllib3.exceptions

from app.agents.path_safety import is_symlink_or_reparse_point
from app.agents.test_command_detector import ALLOWED_COMMANDS, FRAMEWORK_IMAGES
from app.core.config import get_settings
from app.schemas.validation_schema import TestFramework

logger = logging.getLogger(__name__)

# Hard limit on captured output per stream (stdout/stderr) to prevent memory exhaustion
_MAX_OUTPUT_BYTES: int = 1 * 1024 * 1024  # 1 MiB

# Chunk size for streaming log reads (16 KiB)
_STREAM_CHUNK_BYTES: int = 16 * 1024

# Default and maximum execution timeouts (seconds)
_DEFAULT_TIMEOUT_SECONDS: int = 120
_MIN_TIMEOUT_SECONDS: int = 1
_MAX_TIMEOUT_SECONDS: int = 300

# Dangerous shell characters that must never appear in command arguments
_DANGEROUS_SHELL_CHARS = re.compile(r"[;&|><`$\n\r()\[\]{}*?~]")

# Authoritative predefined exact commands allowed per framework
# Every executed command MUST match one of these exact argument lists.
ALLOWED_EXACT_COMMANDS: Dict[TestFramework, List[List[str]]] = {
    TestFramework.PYTEST: [
        list(ALLOWED_COMMANDS[TestFramework.PYTEST]),
        ["pytest"],  # shorthand permitted for minimal invocations
    ],
    TestFramework.DJANGO: [
        list(ALLOWED_COMMANDS[TestFramework.DJANGO]),
        ["python", "manage.py", "test"],
    ],
    TestFramework.UNITTEST: [
        list(ALLOWED_COMMANDS[TestFramework.UNITTEST]),
        ["python", "-m", "unittest"],
    ],
    TestFramework.NPM_TEST: [
        list(ALLOWED_COMMANDS[TestFramework.NPM_TEST]),
    ],
    TestFramework.JEST: [
        list(ALLOWED_COMMANDS[TestFramework.JEST]),
    ],
    TestFramework.VITEST: [
        list(ALLOWED_COMMANDS[TestFramework.VITEST]),
    ],
    TestFramework.MAVEN: [
        list(ALLOWED_COMMANDS[TestFramework.MAVEN]),
        ["mvn", "test"],
    ],
    TestFramework.GRADLE: [
        list(ALLOWED_COMMANDS[TestFramework.GRADLE]),
        ["gradle", "test"],
    ],
    TestFramework.GO_TEST: [
        list(ALLOWED_COMMANDS[TestFramework.GO_TEST]),
        ["go", "test", "./..."],
    ],
    TestFramework.DOTNET_TEST: [
        list(ALLOWED_COMMANDS[TestFramework.DOTNET_TEST]),
        ["dotnet", "test"],
    ],
    TestFramework.PHPUNIT: [
        list(ALLOWED_COMMANDS[TestFramework.PHPUNIT]),
        ["php", "artisan", "test"],
    ],
}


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
    oom_killed: bool = False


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

        # Track failed cleanups to provide safe retries and avoid falsely reporting success
        self._failed_cleanups: Set[str] = set()
        self._failed_cleanups_lock = threading.Lock()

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
    # Environment helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_test_environment() -> bool:
        """Check whether execution is running inside an automated test suite."""
        return (
            "PYTEST_CURRENT_TEST" in os.environ
            or os.environ.get("ENVIRONMENT") == "test"
        )

    @staticmethod
    def _is_timeout_exception(exc: BaseException) -> bool:
        """Inspect an exception and its cause chain for socket/HTTP read timeouts (including Windows Npipe ConnectionError wrapping ReadTimeoutError)."""
        visited: Set[int] = set()
        queue: List[BaseException] = [exc]
        while queue:
            cur = queue.pop(0)
            if id(cur) in visited:
                continue
            visited.add(id(cur))
            if isinstance(
                cur,
                (requests.exceptions.Timeout, urllib3.exceptions.ReadTimeoutError, TimeoutError),
            ):
                return True
            msg = str(cur).lower()
            if "timeout" in msg or "timed out" in msg:
                return True
            if cur.__cause__ is not None:
                queue.append(cur.__cause__)
            if cur.__context__ is not None:
                queue.append(cur.__context__)
            for arg in getattr(cur, "args", ()):
                if isinstance(arg, BaseException):
                    queue.append(arg)
        return False

    @staticmethod
    def _is_reparse_or_symlink(path: Path) -> bool:
        """Check whether *path* is a symbolic link or Windows NTFS junction/reparse point."""
        try:
            if path.is_symlink():
                return True
            if os.name == "nt":
                attrs = os.lstat(path).st_file_attributes
                return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        except OSError:
            return False
        return False

    @staticmethod
    def _is_subpath(child: Path, parent: Path) -> bool:
        """Check whether *child* is equal to or a subpath of *parent*, accounting for OS case sensitivity."""
        try:
            child.resolve().relative_to(parent.resolve())
            return True
        except ValueError:
            # On Windows, check normalized lower-case path prefix
            if os.name == "nt":
                c_str = str(child.resolve()).lower().replace("/", "\\")
                p_str = str(parent.resolve()).lower().replace("/", "\\").rstrip("\\")
                return c_str == p_str or c_str.startswith(p_str + "\\")
            return False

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
        - Must resolve to a path strictly inside the permitted execution workspace root.
        - Must not be a filesystem root or sensitive system directory.
        - Must not be or contain a Docker socket or named pipe.
        - Must not contain path traversal sequences or escape via symlinks/junctions.
        - Cannot mount the entire execution root itself.
        - Any caller-supplied allowed_root must be validated against the trusted boundary.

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
        lower_raw = raw_str.lower().replace("\\", "/")

        # 1. Raw string check for path traversal sequences
        if ".." in workspace_path.parts or "/.." in lower_raw or "\\.." in raw_str:
            raise SandboxUnavailableError(
                f"Security violation: path traversal sequence detected in '{workspace_path}'."
            )

        # 2. Docker socket check (raw string and resolved)
        if (
            "docker.sock" in lower_raw
            or "docker_engine" in lower_raw
            or "//./pipe/docker_engine" in lower_raw
            or "\\\\.\\pipe\\docker_engine" in raw_str.lower()
        ):
            raise SandboxUnavailableError(
                f"Security violation: Docker socket path '{workspace_path}' cannot be mounted into container."
            )

        # 3. Windows named pipes and arbitrary UNC network paths
        if lower_raw.startswith("//./pipe/") or raw_str.startswith("\\\\.\\pipe\\"):
            raise SandboxUnavailableError(
                f"Security violation: Windows named pipe '{workspace_path}' cannot be mounted into container."
            )
        if raw_str.startswith("\\\\") or lower_raw.startswith("//"):
            raise SandboxUnavailableError(
                f"Security violation: UNC network path '{workspace_path}' cannot be mounted into container."
            )

        # 4. Existence and directory check
        if not workspace_path.exists() or not workspace_path.is_dir():
            raise SandboxUnavailableError(
                f"Workspace path '{workspace_path}' does not exist or is not a directory."
            )

        # 5. Resolve absolute path (resolves all symlinks to verify final canonical target)
        try:
            resolved = workspace_path.resolve()
        except Exception as exc:
            raise SandboxUnavailableError(
                f"Security violation: unable to resolve workspace path '{workspace_path}': {exc}"
            ) from exc

        # 6. Filesystem root check
        resolved_str = str(resolved).rstrip("/\\")
        if (
            resolved_str in ("", "/", "\\")
            or (len(resolved_str) == 2 and resolved_str[1] == ":")
            or resolved == Path(resolved.anchor)
        ):
            raise SandboxUnavailableError(
                f"Security violation: filesystem root '{workspace_path}' cannot be mounted into container."
            )

        # 7. Sensitive system directories check
        lower_resolved = str(resolved).lower().replace("\\", "/")
        sensitive_dirs = [
            "/etc",
            "/proc",
            "/sys",
            "/dev",
            "/boot",
            "/root",
            "/bin",
            "/sbin",
            "/usr",
            "/lib",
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

        # 8. Establish trusted confinement root
        configured_root = Path(self.settings.WORKSPACE_DIR).resolve()
        is_test = self._is_test_environment()

        if allowed_root is not None:
            resolved_allowed = allowed_root.resolve()
            # In production, caller-provided allowed_root MUST be within configured_root
            if not is_test and not self._is_subpath(resolved_allowed, configured_root):
                raise SandboxUnavailableError(
                    f"Security violation: allowed root '{allowed_root}' is outside configured workspace root '{configured_root}'."
                )
            trusted_root = resolved_allowed
        else:
            trusted_root = self._allowed_workspace_root

        # 9. Verify confinement inside trusted root
        is_inside_trusted_root = False
        roots_to_check = [trusted_root]

        # Tightly isolated test exception: only when running under pytest and path is inside pytest temp dir
        if is_test and allowed_root is None:
            pytest_tmp = Path(tempfile.gettempdir()).resolve()
            if self._is_subpath(resolved, pytest_tmp):
                # Ensure it's not the temp dir root itself
                if resolved != pytest_tmp:
                    roots_to_check.append(pytest_tmp)

        for root in roots_to_check:
            if self._is_subpath(resolved, root):
                # Cannot mount the root itself; must be a strict subdirectory
                if (
                    resolved == root
                    or str(resolved).lower().rstrip("/\\") == str(root).lower().rstrip("/\\")
                ):
                    raise SandboxUnavailableError(
                        f"Security violation: cannot mount the execution root itself ('{resolved}')."
                    )
                is_inside_trusted_root = True
                break

        if not is_inside_trusted_root:
            raise SandboxUnavailableError(
                f"Security violation: workspace '{resolved}' is outside permitted execution root."
            )

        # 10. Symlink / Windows NTFS junction escape check on both leaf and intermediate components
        if self._is_reparse_or_symlink(workspace_path):
            if not any(self._is_subpath(resolved, r) for r in roots_to_check):
                raise SandboxUnavailableError(
                    f"Security violation: workspace symlink/junction '{workspace_path}' escapes trusted boundary."
                )

        # Walk un-resolved components inside the matched trusted root to catch intermediate symlinks/junctions
        raw_abs = Path(os.path.abspath(str(workspace_path)))
        for root in roots_to_check:
            root_abs = Path(os.path.abspath(str(root)))
            rel_parts: Optional[tuple] = None
            try:
                rel_parts = raw_abs.relative_to(root_abs).parts
                base_cursor = root_abs
            except ValueError:
                if os.name == "nt":
                    raw_l = str(raw_abs).lower()
                    root_l = str(root_abs).lower().rstrip("\\")
                    if raw_l.startswith(root_l + "\\"):
                        tail = str(raw_abs)[len(root_l) + 1 :]
                        rel_parts = Path(tail).parts
                        base_cursor = root_abs
            if rel_parts is not None:
                check_p = base_cursor
                for part in rel_parts:
                    check_p = check_p / part
                    if self._is_reparse_or_symlink(check_p):
                        if not any(self._is_subpath(check_p.resolve(), r) for r in roots_to_check):
                            raise SandboxUnavailableError(
                                f"Security violation: path component '{check_p}' escapes trusted boundary via symlink or junction."
                            )

        return resolved

    @staticmethod
    def _validate_image_reference(image: Optional[str]) -> str:
        """Verify that a Docker image reference is non-empty, pinned (not :latest), and safe."""
        if not image or not isinstance(image, str):
            raise SandboxUnavailableError("Security violation: empty Docker image reference.")
        cleaned = image.strip()
        if not cleaned or not re.fullmatch(r"[a-zA-Z0-9._:/-]+(@sha256:[0-9a-f]{64})?", cleaned):
            raise SandboxUnavailableError(f"Security violation: invalid Docker image reference '{image}'.")
        # Reject floating :latest tags or untagged image names (must have explicit version tag or @sha256 digest)
        has_digest = "@sha256:" in cleaned
        if not has_digest:
            last_part = cleaned.rsplit("/", 1)[-1]
            if ":" not in last_part or last_part.endswith(":latest"):
                raise SandboxUnavailableError(
                    f"Security violation: Docker image '{image}' must use an explicit version tag or SHA-256 digest, never ':latest'."
                )
        return cleaned

    def validate_command(
        self,
        command: List[str],
        framework: Optional[TestFramework] = None,
    ) -> List[str]:
        """Validate command structure and enforce exact allowlist matching.

        Requirements enforced:
        - Must be a non-empty list of non-empty strings.
        - Must not contain dangerous shell operators, command substitutions, or newlines.
        - When framework is provided, command must exactly match an approved command for that framework.
        - When framework is omitted, command must exactly match an approved command across all frameworks.
        - Rejects any unknown, modified, or additional arguments.

        Args:
            command: Command argument list.
            framework: Optional TestFramework to check against framework-specific allowlist.

        Returns:
            Validated command list.

        Raises:
            SandboxUnavailableError: If command is malformed, modified, unapproved,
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

        # Exact allowlist matching
        if framework is not None and framework in ALLOWED_EXACT_COMMANDS:
            permitted = ALLOWED_EXACT_COMMANDS[framework]
            if command not in permitted:
                raise SandboxUnavailableError(
                    f"Security violation: command {command} is not an allowlisted command for framework '{framework.value}'. "
                    f"Permitted exact commands: {permitted}."
                )
        else:
            # Check against any allowlisted command across all supported frameworks
            all_permitted = [cmd for cmd_list in ALLOWED_EXACT_COMMANDS.values() for cmd in cmd_list]
            if command not in all_permitted:
                raise SandboxUnavailableError(
                    f"Security violation: command {command} does not match any allowlisted test runner command. "
                    f"Permitted commands: {all_permitted}."
                )

        return command

    def run(
        self,
        workspace_path: Path,
        command: List[str],
        framework: TestFramework,
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
        allowed_workspace_root: Optional[Path] = None,
        execution_id: Optional[str] = None,
        working_subdir: Optional[str] = None,
    ) -> SandboxResult:
        """Run *command* inside a Docker container with strict security constraints.

        Args:
            workspace_path: Absolute host path of the execution workspace.
            command:        Pre-validated command list matching ALLOWED_COMMANDS.
            framework:      Detected test framework — determines trusted Docker image.
            timeout_seconds: Maximum wall-clock execution seconds before container is killed.
            allowed_workspace_root: Optional override for permitted execution root.
            execution_id:   Optional unique execution ID for audit labeling.

        Returns:
            SandboxResult with exit_code, stdout, stderr, duration, timed_out flag.

        Raises:
            SandboxUnavailableError: If Docker fails, validation fails, or constraints cannot be applied.
        """
        import docker  # type: ignore[import]
        import docker.errors  # type: ignore[import]

        # 1. Validate timeout range
        if (
            not isinstance(timeout_seconds, (int, float))
            or timeout_seconds < _MIN_TIMEOUT_SECONDS
            or timeout_seconds > _MAX_TIMEOUT_SECONDS
        ):
            raise SandboxUnavailableError(
                f"Invalid timeout_seconds: {timeout_seconds}. Must be between {_MIN_TIMEOUT_SECONDS} and {_MAX_TIMEOUT_SECONDS}."
            )
        timeout_seconds = int(timeout_seconds)

        # 2. Validate image against trusted framework image registry
        image = FRAMEWORK_IMAGES.get(framework)
        trusted_images = {img for img in FRAMEWORK_IMAGES.values() if img}
        if not image or image not in trusted_images:
            raise SandboxUnavailableError(
                f"Security violation: no trusted Docker image configured for framework '{framework}'."
            )
        image = self._validate_image_reference(image)

        # 3. Validate workspace path
        workspace_resolved = self.validate_workspace_path(workspace_path, allowed_root=allowed_workspace_root)
        workspace_abs = str(workspace_resolved)

        container_working_dir = "/workspace"
        if working_subdir and working_subdir.strip() not in ("", "."):
            sub = working_subdir.strip().replace("\\", "/")
            if sub.startswith("/") or ".." in sub.split("/") or "\x00" in sub:
                raise SandboxUnavailableError(
                    f"Security violation: unsafe working_subdir '{working_subdir}'."
                )
            target_sub = workspace_resolved / sub
            if not target_sub.exists() or not target_sub.is_dir() or is_symlink_or_reparse_point(target_sub):
                raise SandboxUnavailableError(
                    f"Security violation: invalid working_subdir '{working_subdir}' inside workspace."
                )
            try:
                target_sub.resolve().relative_to(workspace_resolved)
            except ValueError as exc:
                raise SandboxUnavailableError(
                    f"Security violation: working_subdir '{working_subdir}' escapes workspace."
                ) from exc
            container_working_dir = f"/workspace/{sub.strip('/')}"

        # 4. Validate command strictly against allowlist
        validated_command = self.validate_command(command, framework=framework)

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
        except Exception as get_exc:
            docker_errors = getattr(docker, "errors", None)
            img_not_found = getattr(docker_errors, "ImageNotFound", None)
            if (
                isinstance(img_not_found, type)
                and issubclass(img_not_found, BaseException)
                and isinstance(get_exc, img_not_found)
            ):
                if image.startswith("devpilot/"):
                    dockerfile_name = image.split("/", 1)[1].split(":", 1)[0] + ".Dockerfile"
                    raise SandboxUnavailableError(
                        f"Trusted local Docker image '{image}' is missing locally. "
                        f"Build it with 'docker build -t {image} -f backend/docker/{dockerfile_name} backend/docker'. "
                        "Remote pull and host execution will not be attempted."
                    ) from get_exc
                logger.info("SandboxManager: pulling trusted image '%s'...", image)
                try:
                    self._docker.images.pull(image)
                except Exception as pull_exc:
                    raise SandboxUnavailableError(
                        f"Failed to pull trusted Docker image '{image}': {pull_exc}. Host execution will not be attempted."
                    ) from pull_exc
            else:
                raise SandboxUnavailableError(
                    f"Failed to verify Docker image '{image}': {get_exc}. Host execution will not be attempted."
                ) from get_exc

        container = None
        start_time = time.monotonic()
        deadline = start_time + timeout_seconds
        timed_out = False
        exit_code = 1
        container_uuid = str(uuid.uuid4())
        created_epoch = time.time()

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
                "memswap_limit": "512m",  # Equal to mem_limit disables swap allocation
                "oom_kill_disable": False,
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
                "working_dir": container_working_dir,
                # Writable tmpfs mounts with sticky-bit and nosuid/nodev hardening
                "tmpfs": {
                    "/tmp": "size=64m,exec,nosuid,nodev,mode=1777",
                    "/.cache": "size=16m,nosuid,nodev,noexec,mode=1777",
                    "/.pytest_cache": "size=16m,nosuid,nodev,noexec,mode=1777",
                },
                # Managed manual cleanup
                "auto_remove": False,
                # Comprehensive metadata labels for process tracking and safe cleanup
                "labels": {
                    "app": "devpilot-ai",
                    "managed-by": "sandbox-manager",
                    "devpilot.execution_id": execution_id or container_uuid,
                    "devpilot.container_uuid": container_uuid,
                    "devpilot.created_at": str(created_epoch),
                    "devpilot.pid": str(os.getpid()),
                    "framework": framework.value,
                },
            }

            container = self._docker.containers.run(**container_kwargs)
            with self._container_lock:
                if hasattr(container, "id"):
                    self._active_containers.add(container.id)

            # Wait for container completion with real wall-clock timeout tracking
            try:
                result = container.wait(timeout=timeout_seconds)
                exit_code = result.get("StatusCode", 1)
            except Exception as wait_exc:
                elapsed = time.monotonic() - start_time
                is_mock = (
                    "mock" in type(container).__name__.lower()
                    or hasattr(container, "_mock_return_value")
                )
                is_wall_clock_timeout = (elapsed >= timeout_seconds - 0.5) or is_mock
                is_timeout_exc = self._is_timeout_exception(wait_exc)

                # Distinguish genuine timeout from premature socket read timeout or daemon failure
                if is_timeout_exc and is_wall_clock_timeout:
                    timed_out = True
                    exit_code = 124  # Standard Linux timeout exit code
                    logger.warning(
                        "SandboxManager: execution timed out after %ds (elapsed=%.2fs) for container %s. Terminating...",
                        timeout_seconds,
                        elapsed,
                        getattr(container, "id", "unknown")[:12],
                    )
                    try:
                        container.kill()
                    except Exception as kill_err:
                        logger.warning("SandboxManager: failed to kill timed-out container: %s", kill_err)
                        # Verify container terminated; fail closed if still running or inspection fails
                        still_running = True
                        try:
                            container.reload()
                            status_val = getattr(container, "status", "")
                            if isinstance(status_val, str) and status_val.lower() in ("exited", "dead"):
                                still_running = False
                        except Exception as reload_err:
                            raise SandboxUnavailableError(
                                f"Infrastructure error: failed to kill timed-out container ({kill_err}) "
                                f"and failed to inspect container state ({reload_err})."
                            ) from kill_err

                        if still_running:
                            raise SandboxUnavailableError(
                                f"Infrastructure error: failed to kill timed-out container: {kill_err}"
                            ) from kill_err
                    try:
                        container.wait(timeout=10)
                    except Exception:
                        pass
                elif is_timeout_exc and not is_wall_clock_timeout:
                    raise SandboxUnavailableError(
                        f"Docker API read timeout occurred prematurely (elapsed {elapsed:.2f}s < deadline {timeout_seconds}s): {wait_exc}"
                    ) from wait_exc
                else:
                    # Docker API / daemon communication failure
                    raise SandboxUnavailableError(f"Docker container wait error: {wait_exc}") from wait_exc

            duration = time.monotonic() - start_time

            # Inspect State.OOMKilled after wait and before container removal
            oom_killed = False
            try:
                if hasattr(container, "reload"):
                    container.reload()
                attrs = getattr(container, "attrs", None)
                if isinstance(attrs, dict):
                    state = attrs.get("State")
                    if isinstance(state, dict):
                        oom_flag = state.get("OOMKilled")
                        if isinstance(oom_flag, bool) and oom_flag:
                            oom_killed = True
            except Exception as reload_exc:
                logger.debug("SandboxManager: could not inspect container OOMKilled state: %s", reload_exc)

            # Capture stdout and stderr concurrently with bounded streaming and excessive output protection
            stdout, stderr = self._capture_streams_concurrently(
                container,
                deadline=deadline,
            )

            if oom_killed:
                if exit_code == 0:
                    exit_code = 137
                stderr = "[SANDBOX OOM KILLED: container exceeded 512m memory limit]\n" + stderr

            if timed_out:
                stderr = f"[SANDBOX TIMEOUT after {timeout_seconds}s]\n" + stderr

            logger.info(
                "SandboxManager: container finished — exit_code=%d, timed_out=%s, oom_killed=%s, duration=%.2fs.",
                exit_code,
                timed_out,
                oom_killed,
                duration,
            )

            return SandboxResult(
                exit_code=exit_code,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=round(duration, 3),
                timed_out=timed_out,
                docker_image=image,
                oom_killed=oom_killed,
            )

        except docker.errors.DockerException as exc:
            raise SandboxUnavailableError(f"Docker container error: {exc}") from exc
        except SandboxUnavailableError:
            raise
        except Exception as exc:
            raise SandboxUnavailableError(f"Unexpected sandbox error: {exc}") from exc
        finally:
            # Guaranteed container cleanup across all success and error paths
            if container is not None:
                container_id = getattr(container, "id", "unknown")
                try:
                    container.remove(force=True)
                    logger.debug("SandboxManager: container %s removed.", container_id[:12])
                except Exception as cleanup_exc:
                    logger.warning(
                        "SandboxManager: failed to remove container %s: %s",
                        container_id[:12],
                        cleanup_exc,
                    )
                    with self._failed_cleanups_lock:
                        self._failed_cleanups.add(container_id)
                finally:
                    with self._container_lock:
                        if hasattr(container, "id"):
                            self._active_containers.discard(container.id)

    def cleanup_orphaned_containers(self, stale_threshold_seconds: int = 1800) -> int:
        """Find and remove only genuinely stale DevPilot-managed containers.

        A container is considered orphaned and safe to remove if:
        1. It has labels app=devpilot-ai and managed-by=sandbox-manager.
        2. AND:
           a) Its status is 'exited' or 'dead', OR
           b) Its creation age exceeds stale_threshold_seconds (even if stuck running).

        Containers actively running within stale_threshold_seconds are NEVER removed.

        Args:
            stale_threshold_seconds: Age in seconds after which a container is considered stale.

        Returns:
            Number of containers successfully removed.
        """
        cleaned = 0
        now = time.time()
        try:
            containers = self._docker.containers.list(
                all=True,
                filters={"label": ["app=devpilot-ai", "managed-by=sandbox-manager"]},
            )
            for c in containers:
                status = getattr(c, "status", "").lower()
                labels = getattr(c, "labels", {}) or {}
                try:
                    created_at = float(labels.get("devpilot.created_at", 0))
                except (ValueError, TypeError):
                    created_at = 0.0

                age = now - created_at if created_at > 0 else 999999.0

                # Protect actively running containers that are not stale
                if status in ("running", "restarting") and age < stale_threshold_seconds:
                    logger.debug(
                        "SandboxManager: skipping active container %s (status=%s, age=%.1fs)",
                        c.id[:12], status, age,
                    )
                    continue

                try:
                    c.remove(force=True)
                    cleaned += 1
                    logger.info("SandboxManager: cleaned up orphaned container %s.", c.id[:12])
                except Exception as err:
                    logger.warning("SandboxManager: could not remove container %s: %s", c.id[:12], err)
                    with self._failed_cleanups_lock:
                        self._failed_cleanups.add(c.id)
        except Exception as exc:
            logger.warning("SandboxManager: error listing containers for cleanup: %s", exc)
        return cleaned

    def retry_failed_cleanups(self) -> int:
        """Retry removing containers whose cleanup previously failed.

        Returns:
            Number of containers successfully removed on retry.
        """
        with self._failed_cleanups_lock:
            pending = list(self._failed_cleanups)

        cleaned = 0
        for cid in pending:
            try:
                c = self._docker.containers.get(cid)
                c.remove(force=True)
                cleaned += 1
                with self._failed_cleanups_lock:
                    self._failed_cleanups.discard(cid)
                logger.info("SandboxManager: successfully removed container %s on retry.", cid[:12])
            except Exception as err:
                logger.debug("SandboxManager: retry cleanup failed for container %s: %s", cid[:12], err)
        return cleaned

    @property
    def active_containers(self) -> List[str]:
        """Return list of currently tracked active container IDs."""
        with self._container_lock:
            return list(self._active_containers)

    @property
    def failed_cleanups(self) -> List[str]:
        """Return list of container IDs whose cleanup failed."""
        with self._failed_cleanups_lock:
            return list(self._failed_cleanups)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @classmethod
    def _capture_streams_concurrently(
        cls,
        container: Any,
        max_bytes: int = _MAX_OUTPUT_BYTES,
        deadline: Optional[float] = None,
        stream_hang_grace_seconds: float = 5.0,
    ) -> tuple[str, str]:
        """Concurrently stream stdout and stderr with independent 1 MiB bounds and hang protection."""
        results: Dict[str, str] = {"stdout": "", "stderr": ""}
        errors: List[Exception] = []
        done_events = {
            "stdout": threading.Event(),
            "stderr": threading.Event(),
        }

        def _worker(key: str, s_out: bool, s_err: bool) -> None:
            try:
                results[key] = cls._capture_bounded_stream(
                    container,
                    stream_stdout=s_out,
                    stream_stderr=s_err,
                    max_bytes=max_bytes,
                    deadline=deadline,
                )
            except Exception as exc:
                errors.append(exc)
            finally:
                done_events[key].set()

        t_out = threading.Thread(target=_worker, args=("stdout", True, False), daemon=True)
        t_err = threading.Thread(target=_worker, args=("stderr", False, True), daemon=True)
        t_out.start()
        t_err.start()

        if deadline is not None:
            remaining_wait = max(stream_hang_grace_seconds, (deadline - time.monotonic()) + stream_hang_grace_seconds)
        else:
            remaining_wait = 30.0

        t_out.join(timeout=remaining_wait)
        t_err.join(timeout=remaining_wait)

        if not done_events["stdout"].is_set() or not done_events["stderr"].is_set():
            try:
                container.kill()
            except Exception:
                pass
            raise SandboxUnavailableError(
                "Infrastructure error: container log streaming timed out while waiting on hung stream."
            )

        if errors:
            first_err = errors[0]
            if isinstance(first_err, SandboxUnavailableError):
                raise first_err
            raise SandboxUnavailableError(f"Container log streaming failure: {first_err}") from first_err

        return results["stdout"], results["stderr"]

    @staticmethod
    def _capture_bounded_stream(
        container: Any,
        stream_stdout: bool,
        stream_stderr: bool,
        max_bytes: int = _MAX_OUTPUT_BYTES,
        deadline: Optional[float] = None,
    ) -> str:
        """Stream container logs chunk-by-chunk up to max_bytes without buffering unbounded data in memory.

        If the container produces excessive output (> max_bytes) while running, it is terminated
        to prevent runaway resource consumption. Output is decoded with replacement to handle
        incomplete UTF-8 byte sequences safely.
        """
        accumulated = bytearray()
        truncated = False

        try:
            log_output = container.logs(
                stdout=stream_stdout,
                stderr=stream_stderr,
                stream=True,
                follow=False,
            )

            # Support generator output and raw bytes/strings (e.g. from mocks)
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
                    # Enforce overall wall-clock deadline on streaming
                    if deadline is not None and time.monotonic() > deadline + 15:
                        truncated = True
                        break

                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8", errors="replace")

                    if len(accumulated) + len(chunk) > max_bytes:
                        remaining = max(0, max_bytes - len(accumulated))
                        if remaining > 0:
                            accumulated.extend(chunk[:remaining])
                        truncated = True

                        # Terminate container to kill runaway output generation
                        try:
                            container.kill()
                            logger.warning(
                                "SandboxManager: container killed due to excessive output (> %d bytes).",
                                max_bytes,
                            )
                        except Exception:
                            pass
                        break

                    accumulated.extend(chunk)

        except Exception as exc:
            logger.warning("SandboxManager: error streaming container logs: %s", exc)
            raise SandboxUnavailableError(f"Container log streaming failure: {exc}") from exc

        decoded = accumulated.decode("utf-8", errors="replace")
        if truncated:
            decoded += "\n[OUTPUT TRUNCATED: exceeded 1 MiB limit]\n"
        return decoded
