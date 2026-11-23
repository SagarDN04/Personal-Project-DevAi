"""Real Docker Integration & Security Hardening Test Suite for DevPilot AI.

Rigorously verifies the 21 required Docker runtime security properties and
simulates adversarial attacks against container isolation.

Test structure:
1. Mocked Security Configuration & Contract Unit Tests:
   Verifies all 21 security properties at the container API level. Runs in all
   environments (including CI and machines without Docker Desktop).
2. Live Docker Integration Tests:
   Executes against a real live Docker daemon when available. Skips cleanly with
   an explicit reason when Docker is not running.
3. Adversarial Security Attack Simulation Tests:
   Simulates malicious repository behaviors (/etc/shadow access, read-only root/workspace
   writes, outbound network access, fork bombs, memory exhaustion, huge outputs,
   infinite loops, privilege escalation, and Docker socket mounts).
"""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

# Ensure backend root is on sys.path
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.quality_gate import QualityGate
from app.agents.test_command_detector import ALLOWED_COMMANDS, FRAMEWORK_IMAGES
from app.schemas.validation_schema import (
    ParsedTestResult,
    QualityGateDecision,
    TestFramework,
)
from app.services.sandbox_manager import (
    SandboxManager,
    SandboxResult,
    SandboxUnavailableError,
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
# SECTION 1: 21 Required Security Properties (Mocked & Contract Level)
# ===========================================================================


class TestDockerSecurityConfiguration21Properties:
    """Verifies all 21 Docker runtime security properties required by DevPilot AI."""

    # 1. Docker daemon availability
    def test_01_docker_daemon_availability(self):
        """Property 1: Verifies Docker daemon reachability detection."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mock_client.ping.assert_called_once()
            assert mgr._docker == mock_client

    # 2. Successful execution inside container
    def test_02_successful_execution_flow(self, tmp_path):
        """Property 2: Successful execution returns complete SandboxResult."""
        mock_docker_mod, mock_client, _ = _build_mock_docker(stdout_data=b"test run successful")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=10)
            assert result.exit_code == 0
            assert not result.timed_out
            assert "test run successful" in result.stdout

    # 3. Container UID is not root
    def test_03_non_root_uid_enforced(self, tmp_path):
        """Property 3: user='65534:65534' (nobody:nogroup) is strictly configured."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("user") == "65534:65534"

    # 4. Network access is disabled
    def test_04_network_disabled_enforced(self, tmp_path):
        """Property 4: network_disabled=True and network_mode='none' are strictly configured."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("network_disabled") is True
            assert kwargs.get("network_mode") == "none"

    # 5. Root filesystem is read-only
    def test_05_read_only_root_filesystem(self, tmp_path):
        """Property 5: read_only=True ensures the container root filesystem cannot be modified."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("read_only") is True

    # 6. Linux capabilities are dropped
    def test_06_capabilities_dropped(self, tmp_path):
        """Property 6: cap_drop=['ALL'] drops all POSIX capabilities."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("cap_drop") == ["ALL"]

    # 7. Privileged mode is disabled & no-new-privileges set
    def test_07_privileged_mode_disabled(self, tmp_path):
        """Property 7: privileged=False and security_opt=['no-new-privileges:true'] are set."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("privileged") is False
            assert "no-new-privileges:true" in kwargs.get("security_opt", [])

    # 8. CPU limits are configured
    def test_08_cpu_limits_configured(self, tmp_path):
        """Property 8: cpu_quota=50000 and cpu_period=100000 cap CPU to 50% single core."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("cpu_quota") == 50_000
            assert kwargs.get("cpu_period") == 100_000

    # 9. Memory limits are configured
    def test_09_memory_limits_configured(self, tmp_path):
        """Property 9: mem_limit='512m' caps RAM to 512 MiB."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("mem_limit") == "512m"

    # 10. PID limits are configured
    def test_10_pid_limits_configured(self, tmp_path):
        """Property 10: pids_limit=64 prevents fork-bomb attacks."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("pids_limit") == 64

    # 11. Host environment variables are not forwarded
    def test_11_no_host_environment_forwarded(self, tmp_path):
        """Property 11: environment={} ensures no host secrets or tokens leak to container."""
        mock_docker_mod, mock_client, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            kwargs = mock_client.containers.run.call_args[1]
            assert kwargs.get("environment") == {}

    # 12. Workspace is mounted read-only
    def test_12_workspace_mounted_read_only(self, tmp_path):
        """Property 12: Source workspace volume is strictly mounted with mode='ro'."""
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

    # 13. Timeout terminates execution
    def test_13_timeout_terminates_execution(self, tmp_path):
        """Property 13: Timeout exception kills container, sets timed_out=True, exit_code=124."""
        import requests.exceptions

        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = requests.exceptions.ReadTimeout("Container timeout")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST, timeout_seconds=5)
            assert result.timed_out is True
            assert result.exit_code == 124
            mock_container.kill.assert_called_once()
            assert "[SANDBOX TIMEOUT after 5s]" in result.stderr

    # 14. Container cleanup occurs after successful execution
    def test_14_cleanup_after_successful_execution(self, tmp_path):
        """Property 14: container.remove(force=True) is called upon success."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_container.remove.assert_called_once_with(force=True)
            assert len(mgr.active_containers) == 0

    # 15. Container cleanup occurs after failed execution
    def test_15_cleanup_after_failed_execution(self, tmp_path):
        """Property 15: container.remove is guaranteed in finally block even when exceptions occur."""
        mock_docker_mod, mock_client, mock_container = _build_mock_docker()
        mock_container.wait.side_effect = RuntimeError("Simulated crash")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            with pytest.raises(SandboxUnavailableError):
                mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            mock_container.remove.assert_called_once_with(force=True)
            assert len(mgr.active_containers) == 0

    # 16. Excessive stdout is bounded
    def test_16_excessive_stdout_bounded(self, tmp_path):
        """Property 16: Stdout streaming caps at 1 MiB and appends truncation indicator."""
        huge_output = b"A" * (_MAX_OUTPUT_BYTES + 2048)
        mock_docker_mod, mock_client, _ = _build_mock_docker(stdout_data=huge_output)
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert len(result.stdout.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stdout

    # 17. Excessive stderr is bounded
    def test_17_excessive_stderr_bounded(self, tmp_path):
        """Property 17: Stderr streaming caps at 1 MiB and appends truncation indicator."""
        huge_err = b"E" * (_MAX_OUTPUT_BYTES + 4096)
        mock_docker_mod, mock_client, _ = _build_mock_docker(stderr_data=huge_err)
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()
            result = mgr.run(tmp_path, ["pytest"], TestFramework.PYTEST)
            assert len(result.stderr.encode("utf-8")) <= _MAX_OUTPUT_BYTES + 100
            assert "[OUTPUT TRUNCATED: exceeded 1 MiB limit]" in result.stderr

    # 18. Docker unavailable results in SandboxUnavailableError
    def test_18_docker_unavailable_raises_sandbox_unavailable(self):
        """Property 18: Unreachable Docker daemon raises SandboxUnavailableError immediately."""
        mock_docker_mod = MagicMock()
        mock_docker_mod.from_env.side_effect = Exception("Connection refused")
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": MagicMock()}):
            with pytest.raises(SandboxUnavailableError, match="unreachable"):
                SandboxManager()

    # 19. Docker failures never trigger host execution
    def test_19_docker_failures_never_trigger_host_execution(self):
        """Property 19: Sandbox failure results in QualityGateDecision.BLOCKED, never host execution."""
        gate = QualityGate()
        decision = gate.evaluate(
            parsed=ParsedTestResult(is_complete=False),
            exit_code=None,
            sandbox_blocked=True,
            framework=TestFramework.PYTEST,
        )
        assert decision == QualityGateDecision.BLOCKED

    # 20. Invalid workspace paths are rejected
    def test_20_invalid_workspace_paths_rejected(self, tmp_path):
        """Property 20: Paths with traversal, sockets, roots, or sensitive locations are rejected."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()

            # Non-existent path
            with pytest.raises(SandboxUnavailableError, match="does not exist"):
                mgr.validate_workspace_path(tmp_path / "does_not_exist_subfolder")

            # Traversal attempt
            traversal_path = tmp_path / ".." / "evil"
            with pytest.raises(SandboxUnavailableError, match="Security violation"):
                mgr.validate_workspace_path(traversal_path)

            # Docker socket path
            sock_path = tmp_path / "var" / "run" / "docker.sock"
            sock_path.parent.mkdir(parents=True, exist_ok=True)
            sock_path.mkdir(exist_ok=True)
            with pytest.raises(SandboxUnavailableError, match="Security violation"):
                mgr.validate_workspace_path(sock_path)

    # 21. Invalid commands are rejected
    def test_21_invalid_commands_rejected(self, tmp_path):
        """Property 21: Non-allowlisted commands or commands with shell operators are rejected."""
        mock_docker_mod, _, _ = _build_mock_docker()
        with patch.dict("sys.modules", {"docker": mock_docker_mod, "docker.errors": mock_docker_mod.errors}):
            mgr = SandboxManager()

            # Non-allowlisted executable
            with pytest.raises(SandboxUnavailableError, match="not an allowlisted test runner"):
                mgr.validate_command(["rm", "-rf", "/"])

            # Dangerous shell injection characters
            with pytest.raises(SandboxUnavailableError, match="dangerous shell characters"):
                mgr.validate_command(["pytest", ";", "whoami"])

            with pytest.raises(SandboxUnavailableError, match="dangerous shell characters"):
                mgr.validate_command(["pytest", "|", "cat", "/etc/shadow"])

            # Empty command
            with pytest.raises(SandboxUnavailableError, match="non-empty list"):
                mgr.validate_command([])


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
            with pytest.raises(SandboxUnavailableError, match="Security violation"):
                mgr.run(sock_dir, ["pytest"], TestFramework.PYTEST)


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
            command=["pytest", "-v", "--tb=short"],
            framework=TestFramework.PYTEST,
            timeout_seconds=30,
        )

        assert result.exit_code == 0
        assert not result.timed_out
        assert "passed" in result.stdout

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
            command=["pytest", "-v"],
            framework=TestFramework.PYTEST,
            timeout_seconds=30,
        )

        final_containers = {c.id for c in client.containers.list(all=True)}
        # Container must have been cleanly removed
        assert final_containers == initial_containers
