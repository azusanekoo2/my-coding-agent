"""跨平台 OS 级命令沙箱（加固版）：
1. 缓存与临时目录重定向（make_sandbox_env）
2. 工作区内保护区只读覆盖（.git / .vscode / .hooks.json / .skills / .env）
3. 路径 realpath 规范化（解决 macOS /tmp /var 软链接）
4. 防孤儿进程逃逸（bwrap --die-with-parent / Docker --init + atexit / 进程组超时清理）
"""

import atexit
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess

DEFAULT_DOCKER_IMAGE = os.environ.get("SANDBOX_IMAGE", "python:3.12-slim")
WINDOWS_DOCKER_FALLBACK = Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")

# 工作区内必须覆盖为只读的“保护区”，防止沙箱内篡改后在宿主机触发任意代码执行
PROTECTED_REL_PATHS = (".git", ".vscode", ".hooks.json", ".skills", ".env")


def _find_docker() -> str | None:
    docker = shutil.which("docker")
    if docker:
        return docker
    if os.name == "nt" and WINDOWS_DOCKER_FALLBACK.is_file():
        return str(WINDOWS_DOCKER_FALLBACK)
    return None


def _docker_daemon_ready() -> bool:
    """检查 docker 命令存在且 Docker Desktop 引擎已启动。"""
    docker = _find_docker()
    if not docker:
        return False
    try:
        res = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def make_sandbox_env(base_env: dict[str, str] | None = None, *, cache_root: str = "/tmp/agent_cache") -> dict[str, str]:
    """将常见工具的缓存和临时目录重定向到沙箱可写目录，避免往只读 $HOME/.cache 写入崩溃。"""
    env = dict(base_env or {})
    overrides = {
        "TMPDIR": cache_root,
        "TEMP": cache_root,
        "TMP": cache_root,
        "XDG_CACHE_HOME": cache_root,
        "PIP_CACHE_DIR": f"{cache_root}/pip",
        "npm_config_cache": f"{cache_root}/npm",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    env.update(overrides)
    return env


def _existing_protected_paths(workspace_real: str) -> list[tuple[str, str]]:
    """返回工作区内真实存在的保护区 (相对名, 展开后的绝对路径)，避免挂载不存在路径建空目录。"""
    root = Path(workspace_real)
    found: list[tuple[str, str]] = []
    for rel in PROTECTED_REL_PATHS:
        candidate = root / rel
        if candidate.exists():
            found.append((rel, os.path.realpath(candidate)))
    return found


def build_sandbox_argv(
    backend: str,
    workspace: Path,
    command: str,
    *,
    docker_image: str = DEFAULT_DOCKER_IMAGE,
) -> list[str]:
    """根据沙箱后端构造参数列表（先 realpath 规范化，并抠出工作区内只读保护区）。"""
    ws = os.path.realpath(workspace)
    protected = _existing_protected_paths(ws)

    if backend == "docker":
        docker_bin = _find_docker() or "docker"
        argv = [
            docker_bin, "run", "--rm", "--init", "--network=none",
            "-v", f"{ws}:/workspace",
        ]
        for rel, host_path in protected:
            argv.extend(["-v", f"{host_path}:/workspace/{rel}:ro"])
        argv.extend(["-w", "/workspace", docker_image, "sh", "-c", command])
        return argv

    if backend == "bwrap":
        argv = [
            "bwrap",
            "--die-with-parent",
            "--ro-bind", "/", "/",
            "--bind", ws, ws,
        ]
        for _, host_path in protected:
            argv.extend(["--ro-bind", host_path, host_path])
        argv.extend([
            "--dev", "/dev",
            "--proc", "/proc",
            "--unshare-net",
            "--chdir", ws,
            "sh", "-c", command,
        ])
        return argv

    if backend == "seatbelt":
        escaped_ws = ws.replace('"', '\\"')
        deny_protected = "".join(
            f'(deny file-write* (subpath "{p.replace(chr(34), chr(92) + chr(34))}"))'
            for _, p in protected
        )
        profile = (
            "(version 1)"
            "(allow default)"
            "(deny network*)"
            "(deny file-write*)"
            f'(allow file-write* (subpath "{escaped_ws}") (subpath "/tmp") (subpath "/private/tmp"))'
            f"{deny_protected}"
        )
        return ["sandbox-exec", "-p", profile, "sh", "-c", command]

    raise ValueError(f"不支持的沙箱后端: {backend}")


class CommandSandbox:
    """管理命令沙箱的探测、常驻容器复用、保护区隔离与退出回收。"""

    def __init__(self, mode: str = "off", *, docker_image: str = DEFAULT_DOCKER_IMAGE) -> None:
        self.requested_mode = mode
        self.docker_image = docker_image
        self.backend: str | None = None
        self.notice: str = ""
        self._container_id: str | None = None
        self._resolve_backend(mode)
        atexit.register(self.close)

    @property
    def active(self) -> bool:
        return self.backend is not None

    def _resolve_backend(self, mode: str) -> None:
        if mode == "off":
            return
        system = platform.system()

        if mode == "auto":
            if system == "Darwin":
                candidates = ["seatbelt", "docker"]
            elif system == "Linux":
                candidates = ["bwrap", "docker"]
            else:
                candidates = ["docker"]
        else:
            candidates = [mode]

        for cand in candidates:
            if cand == "docker" and _docker_daemon_ready():
                self.backend = "docker"
                return
            if cand == "bwrap" and system == "Linux" and shutil.which("bwrap"):
                self.backend = "bwrap"
                return
            if cand == "seatbelt" and system == "Darwin" and shutil.which("sandbox-exec"):
                self.backend = "seatbelt"
                return

        self.notice = (
            f"未检测到可用的 OS 沙箱（请求模式: {mode}；如使用 Docker 请先启动 Docker Desktop）。"
            "已安全回退到审核官/人工确认模式。"
        )

    def _ensure_docker_container(self, workspace: Path) -> str:
        """懒启动会话级常驻容器（含 --init 防僵尸进程与只读保护区覆盖挂载）。"""
        if self._container_id:
            return self._container_id
        docker_bin = _find_docker() or "docker"
        ws = os.path.realpath(workspace)
        argv = [
            docker_bin, "run", "-d", "--rm", "--init", "--network=none",
            "-v", f"{ws}:/workspace",
        ]
        for rel, host_path in _existing_protected_paths(ws):
            argv.extend(["-v", f"{host_path}:/workspace/{rel}:ro"])
        argv.extend(["-w", "/workspace", self.docker_image, "sleep", "infinity"])

        res = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            err = (res.stderr or res.stdout or "").strip()
            raise RuntimeError(f"启动常驻沙箱容器失败: {err}")
        self._container_id = res.stdout.strip()
        return self._container_id

    def run(
        self,
        workspace: Path,
        command: str,
        *,
        env: dict[str, str],
        timeout: int = 30,
    ) -> subprocess.CompletedProcess[str]:
        if not self.backend:
            raise RuntimeError("沙箱未激活")

        cache_env = make_sandbox_env()
        if self.backend == "docker":
            docker_bin = _find_docker() or "docker"
            cid = self._ensure_docker_container(workspace)
            # 容器内先确保缓存目录存在，并通过 -e 注入缓存重定向变量
            argv = [docker_bin, "exec", "-w", "/workspace"]
            for k, v in cache_env.items():
                argv.extend(["-e", f"{k}={v}"])
            argv.extend([cid, "sh", "-c", f"mkdir -p /tmp/agent_cache && {command}"])
            return subprocess.run(
                argv,
                cwd=workspace,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )

        # Linux bwrap / macOS seatbelt：注入缓存环境变量 + 独立进程组防超时孤儿进程
        run_env = make_sandbox_env(env)
        argv = build_sandbox_argv(
            self.backend, workspace, command, docker_image=self.docker_image
        )
        proc = subprocess.Popen(
            argv,
            cwd=workspace,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(os.name != "nt"),
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
        except subprocess.TimeoutExpired:
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
            else:
                proc.kill()
            proc.communicate()
            raise

    def close(self) -> None:
        """退出会话时销毁常驻沙箱容器，不留孤儿容器。"""
        if not self._container_id:
            return
        docker_bin = _find_docker() or "docker"
        try:
            subprocess.run(
                [docker_bin, "rm", "-f", self._container_id],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            self._container_id = None
