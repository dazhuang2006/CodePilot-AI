"""CodePilot AI 本地一键启动器。

同时启动：
- FastAPI 后端：http://127.0.0.1:8000
- Vite 前端：http://127.0.0.1:5173
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
BACKEND_PORT = 8000
FRONTEND_PORT = 5173
BACKEND_URL = f"http://127.0.0.1:{BACKEND_PORT}"
FRONTEND_URL = f"http://127.0.0.1:{FRONTEND_PORT}"

KNOWN_BACKEND_PYTHONS = [
    Path(r"D:\program\Anaconda\envs\langgraph\python.exe"),
]


def _configure_console() -> None:
    """避免 Vite 的箭头字符在 GBK 控制台里把日志线程打崩。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, OSError):
            pass


def _print_banner() -> None:
    print("=" * 62, flush=True)
    print(" CodePilot AI · 本地开发环境", flush=True)
    print(f" 后端  {BACKEND_URL}", flush=True)
    print(f" 前端  {FRONTEND_URL}", flush=True)
    print(" Ctrl+C 同时停止前后端", flush=True)
    print("=" * 62, flush=True)


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _wait_port(port: int, process: subprocess.Popen[str], timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _port_open(port):
            return True
        if process.poll() is not None:
            return False
        time.sleep(0.25)
    return False


def _supports_backend(python_exe: str) -> bool:
    try:
        result = subprocess.run(
            [python_exe, "-c", "import uvicorn, langgraph.checkpoint.sqlite"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _find_backend_python() -> str | None:
    candidates = [sys.executable, *[str(path) for path in KNOWN_BACKEND_PYTHONS]]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if Path(candidate).exists() and _supports_backend(candidate):
            return candidate
    return None


def _find_npm() -> str | None:
    return shutil.which("npm") or shutil.which("npm.cmd")


def _child_env() -> dict[str, str]:
    """清掉大小写重复且带 [::1] 的 no_proxy，避免 httpx 解析失败。"""
    env = os.environ.copy()
    for key in list(env):
        if key.lower() == "no_proxy":
            env.pop(key, None)
    env["NO_PROXY"] = "localhost,127.0.0.1,::1"
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _pump_output(process: subprocess.Popen[str], name: str) -> None:
    assert process.stdout is not None
    try:
        for line in iter(process.stdout.readline, ""):
            line = line.rstrip()
            if line:
                print(f"[{name}] {line}", flush=True)
    finally:
        try:
            process.stdout.close()
        except OSError:
            pass


def _stop_process(process: subprocess.Popen[str] | None) -> None:
    if process is None or process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def _run_npm_install(npm: str) -> None:
    print("[frontend] 未发现 node_modules，先执行 npm install …", flush=True)
    command = f'"{npm}" install' if os.name == "nt" else [npm, "install"]
    subprocess.run(
        command,
        cwd=FRONTEND,
        shell=os.name == "nt",
        check=True,
    )


def main() -> int:
    _configure_console()
    parser = argparse.ArgumentParser(description="一键启动 CodePilot AI 前后端")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    for name, port in (("后端", BACKEND_PORT), ("前端", FRONTEND_PORT)):
        if _port_open(port):
            print(f"端口 {port} 已被占用，{name}无法启动。", flush=True)
            print("请先关闭旧的 uvicorn / vite 进程，再运行本脚本。", flush=True)
            return 1

    if not (FRONTEND / "package.json").exists():
        print(f"找不到前端目录：{FRONTEND}", flush=True)
        return 1

    npm = _find_npm()
    if not npm:
        print("找不到 npm，请确认 Node.js 已安装并在 PATH 中。", flush=True)
        return 1

    backend_python = _find_backend_python()
    if not backend_python:
        print("找不到可用的后端 Python。", flush=True)
        print("需要能 import uvicorn 和 langgraph.checkpoint.sqlite。", flush=True)
        print("可把 conda 环境路径加到 main.py 的 KNOWN_BACKEND_PYTHONS。", flush=True)
        return 1

    if not (FRONTEND / "node_modules").exists():
        try:
            _run_npm_install(npm)
        except subprocess.CalledProcessError as exc:
            print(f"npm install 失败（exit {exc.returncode}）。", flush=True)
            return 1

    _print_banner()
    print(f"[backend] python: {backend_python}", flush=True)

    env = _child_env()
    backend: subprocess.Popen[str] | None = None
    frontend: subprocess.Popen[str] | None = None

    try:
        backend = subprocess.Popen(
            [
                backend_python,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(BACKEND_PORT),
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        threading.Thread(
            target=_pump_output, args=(backend, "backend"), daemon=True
        ).start()

        if not _wait_port(BACKEND_PORT, backend):
            print("[backend] 启动失败，请查看上面的日志。", flush=True)
            return 1

        if os.name == "nt":
            frontend_cmd: str | list[str] = f'"{npm}" run dev'
            frontend = subprocess.Popen(
                frontend_cmd,
                cwd=FRONTEND,
                env=env,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        else:
            frontend = subprocess.Popen(
                [npm, "run", "dev"],
                cwd=FRONTEND,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        threading.Thread(
            target=_pump_output, args=(frontend, "frontend"), daemon=True
        ).start()

        if not _wait_port(FRONTEND_PORT, frontend):
            print("[frontend] 启动失败，请查看上面的日志。", flush=True)
            return 1

        print(f"[ready] 后端就绪 {BACKEND_URL}", flush=True)
        print(f"[ready] 前端就绪 {FRONTEND_URL}", flush=True)
        if not args.no_browser:
            threading.Timer(
                0.8, lambda: webbrowser.open(FRONTEND_URL)
            ).start()

        exit_code = 0
        while True:
            if backend.poll() is not None:
                print(f"[backend] 已退出（code {backend.returncode}）。", flush=True)
                exit_code = backend.returncode or 1
                break
            if frontend.poll() is not None:
                print(f"[frontend] 已退出（code {frontend.returncode}）。", flush=True)
                exit_code = frontend.returncode or 1
                break
            time.sleep(0.5)
        return exit_code

    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在停止前后端 …", flush=True)
        return 0
    finally:
        _stop_process(frontend)
        _stop_process(backend)
        print("已停止。", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
