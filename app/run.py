"""启动入口。

运行模式：
1. 飞牛统一网关环境（存在 ``TRIM_APPDEST``）：
   父进程作为监督者，子进程 uvicorn 绑定 ``<TRIM_APPDEST>/app.sock``。
   监督者持续探活，发现子进程退出 / socket 文件被清理 / socket 不可连接时
   自动重建，解决长时间闲置后“socket 文件不存在，只能手动重启”的问题。
2. 本地开发环境：直接绑定 TCP 0.0.0.0:PORT。

辅助模式（供生命周期脚本使用）：
  --serve   只运行 uvicorn（由监督者拉起，也可手动前台运行）
  --check   探测 UDS/TCP 健康状态；正常退出码 0，异常 1
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time

from . import paths

LOG = logging.getLogger('music-downloader')

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HEALTH_REQUEST = (
    b'GET /api/health HTTP/1.1\r\n'
    b'Host: localhost\r\n'
    b'Connection: close\r\n\r\n'
)


# ---------------------------------------------------------------------------
# 探活
# ---------------------------------------------------------------------------

def _read_status(sock: socket.socket, timeout: float = 1.5) -> bool:
    """向已连接的 socket 发送健康检查请求，判断是否返回 200。"""
    sock.settimeout(timeout)
    sock.sendall(_HEALTH_REQUEST)
    data = b''
    while b'\r\n' not in data and len(data) < 8192:
        chunk = sock.recv(1024)
        if not chunk:
            break
        data += chunk
    first_line = data.split(b'\r\n', 1)[0]
    return b' 200' in first_line


def probe_uds(socket_path: str, timeout: float = 1.5) -> bool:
    """通过 Unix Socket 请求 /api/health。"""
    if not socket_path or not os.path.exists(socket_path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(socket_path)
            return _read_status(sock, timeout)
    except OSError:
        return False


def probe_tcp(host: str = '127.0.0.1', port: int = 8000,
              timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            return _read_status(sock, timeout)
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 监督者
# ---------------------------------------------------------------------------

class SocketSupervisor:
    """守护 uvicorn 子进程，并在 socket 异常时自动恢复。"""

    def __init__(self, socket_path: str, check_interval: float = 2.0):
        self.socket_path = socket_path
        self.check_interval = check_interval
        self._child: subprocess.Popen | None = None
        self._app_pidfile = os.path.join(paths.data_dir(), 'run', 'app.pid')
        self._child_pidfile = os.path.join(paths.data_dir(), 'run', 'serve.pid')
        self._stop_event = threading.Event()
        self._lock_file = None
        self._started_at = 0.0
        self._restart_delay = 1.0
        self._probe_failures = 0

    # ---------- 生命周期 ----------

    def run(self) -> int:
        self._install_signal_handlers()
        if not self._acquire_instance_lock():
            LOG.warning('已有监督者实例在运行，本次启动退出')
            return 0

        if not self._prepare_socket():
            return 0

        LOG.info('监督者启动 pid=%s socket=%s', os.getpid(), self.socket_path)
        self._write_app_pidfile()
        self._spawn()

        while not self._stop_event.is_set():
            self._stop_event.wait(self.check_interval)
            if self._stop_event.is_set():
                break
            self._check_and_heal()

        LOG.info('正在停止服务…')
        self._stop_child()
        self._unlink_socket()
        self._remove_app_pidfile()
        LOG.info('监督者已退出')
        return 0

    def _install_signal_handlers(self):
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(signum, self._handle_signal)
            except (ValueError, OSError):
                # 非主线程无法安装信号处理器；正常启动一定在主线程
                pass

    def _handle_signal(self, signum, _frame):
        LOG.info('收到信号 %s，准备退出', signum)
        self._stop_event.set()

    # ---------- 单实例与 socket 准备 ----------

    def _acquire_instance_lock(self) -> bool:
        """用 flock 防止重复启动；True=可以启动，False=已有实例。"""
        lock_path = os.path.join(paths.data_dir(), 'run', 'app.lock')
        try:
            os.makedirs(os.path.dirname(lock_path), exist_ok=True)
            lock_file = open(lock_path, 'a+', encoding='utf-8')
        except OSError as exc:
            LOG.warning('无法创建实例锁 %s：%s（继续启动）', lock_path, exc)
            return True
        try:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_file.close()
            return False
        except ImportError:      # 非 POSIX 平台，退化为不锁
            self._lock_file = lock_file
            return True
        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        self._lock_file = lock_file
        return True

    def _prepare_socket(self) -> bool:
        """确保 socket 所在目录存在；清理上一次残留的 socket。"""
        socket_dir = os.path.dirname(self.socket_path)
        try:
            os.makedirs(socket_dir, exist_ok=True)
        except OSError as exc:
            LOG.error('无法创建 socket 目录 %s：%s', socket_dir, exc)
            return False

        if not os.path.exists(self.socket_path):
            return True

        # 上次监督者被强杀时可能留下 serve 子进程，先按 pidfile 清理
        orphan = self._running_serve_pid()
        if orphan:
            LOG.warning('发现无监督者的残留服务进程 pid=%s，先停止', orphan)
            self._terminate_pid(orphan)
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass
            return True

        if probe_uds(self.socket_path):
            LOG.warning('检测到已有服务在监听 %s，本次启动退出', self.socket_path)
            return False

        try:
            os.unlink(self.socket_path)
            LOG.info('已清理残留 socket：%s', self.socket_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            LOG.error('无法清理残留 socket %s：%s', self.socket_path, exc)
            return False
        return True

    def _running_serve_pid(self) -> int:
        """读取 serve.pid，并确认对应进程确实是本应用的 --serve 子进程。"""
        try:
            with open(self._child_pidfile, 'r', encoding='utf-8') as f:
                pid = int(f.read().strip())
        except (OSError, ValueError):
            return 0
        if pid <= 0:
            return 0
        try:
            os.kill(pid, 0)
        except OSError:
            return 0
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                cmdline = f.read().replace(b'\0', b' ').decode('utf-8', 'replace')
        except OSError:
            return 0
        return pid if ('app.run' in cmdline and '--serve' in cmdline) else 0

    def _terminate_pid(self, pid: int):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.2)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    def _unlink_socket(self):
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            LOG.warning('清理 socket 失败 %s：%s', self.socket_path, exc)

    # ---------- 子进程管理 ----------

    def _spawn(self) -> bool:
        self._unlink_socket()
        env = os.environ.copy()
        env['PYTHONUNBUFFERED'] = '1'
        try:
            self._child = subprocess.Popen(
                [sys.executable, '-m', 'app.run', '--serve'],
                cwd=_ROOT,
                env=env,
                close_fds=True,
            )
        except OSError as exc:
            LOG.error('无法启动服务子进程：%s', exc)
            self._child = None
            return False

        LOG.info('服务子进程已启动 pid=%s', self._child.pid)
        try:
            with open(self._child_pidfile, 'w', encoding='utf-8') as f:
                f.write(str(self._child.pid))
        except OSError as exc:
            LOG.warning('写入 serve.pid 失败：%s', exc)
        self._started_at = time.monotonic()
        if not self._wait_ready():
            LOG.error('服务未能在 %ss 内就绪', self._ready_timeout)
            self._stop_child()
            self._unlink_socket()
            return False

        # 统一网关进程通常以其它用户运行，socket 需要可连接
        try:
            os.chmod(self.socket_path, 0o666)
        except OSError:
            pass
        LOG.info('socket 就绪：%s', self.socket_path)
        self._restart_delay = 1.0
        self._probe_failures = 0
        return True

    _ready_timeout = 20.0

    def _wait_ready(self) -> bool:
        deadline = time.monotonic() + self._ready_timeout
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                return False
            if self._child is None or self._child.poll() is not None:
                return False
            if probe_uds(self.socket_path):
                return True
            time.sleep(0.15)
        return False

    def _stop_child(self):
        child, self._child = self._child, None
        try:
            os.unlink(self._child_pidfile)
        except OSError:
            pass
        if child is None:
            return
        if child.poll() is None:
            try:
                child.terminate()
            except OSError:
                pass
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                LOG.warning('服务子进程未在 8s 内退出，强制结束')
                try:
                    child.kill()
                except OSError:
                    pass
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        LOG.info('服务子进程已退出（code=%s）',
                 child.returncode if child.returncode is not None else '-')

    # ---------- 自愈 ----------

    def _check_and_heal(self):
        # 定期校准 app.pid，避免 pidfile 被误删/写坏后 stop.sh 找不到监督者
        self._write_app_pidfile()
        child = self._child
        if child is None or child.poll() is not None:
            code = None if child is None else child.returncode
            self._restart(f'服务进程已退出（code={code}）')
            return

        if not os.path.exists(self.socket_path):
            self._probe_failures = 0
            self._restart('socket 文件不存在')
            return

        if probe_uds(self.socket_path):
            self._probe_failures = 0
            return

        # 偶发探活失败（例如瞬时繁忙）不立刻重启，连续 3 次才处理
        self._probe_failures += 1
        LOG.warning('socket 探活失败（%s/3）：%s',
                    self._probe_failures, self.socket_path)
        if self._probe_failures >= 3:
            self._probe_failures = 0
            self._restart('socket 连续探活失败')

    def _write_app_pidfile(self):
        expected = str(os.getpid())
        try:
            with open(self._app_pidfile, 'r', encoding='utf-8') as f:
                if f.read().strip() == expected:
                    return
        except OSError:
            pass
        tmp = self._app_pidfile + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(expected)
            os.replace(tmp, self._app_pidfile)
        except OSError as exc:
            LOG.warning('写入 app.pid 失败：%s', exc)

    def _remove_app_pidfile(self):
        try:
            with open(self._app_pidfile, 'r', encoding='utf-8') as f:
                if f.read().strip() != str(os.getpid()):
                    return
        except OSError:
            return
        try:
            os.unlink(self._app_pidfile)
        except OSError:
            pass

    def _restart(self, reason: str):
        LOG.warning('自动恢复服务：%s', reason)
        self._stop_child()
        self._unlink_socket()
        if self._stop_event.wait(self._restart_delay):
            return
        if self._spawn():
            LOG.info('服务已自动恢复')
        else:
            self._restart_delay = min(self._restart_delay * 2, 30.0)
            LOG.warning('%ss 后再次尝试启动', self._restart_delay)


# ---------------------------------------------------------------------------
# uvicorn 运行 / 健康检查
# ---------------------------------------------------------------------------

def _run_server():
    import uvicorn
    from .main import app as fastapi_app

    if os.environ.get('TRIM_APPDEST'):
        os.umask(0)          # socket 需对宿主网关进程可连接
        paths.ensure_dirs()
        config = uvicorn.Config(
            fastapi_app,
            uds=paths.socket_path(),
            log_level='info',
            access_log=False,          # 健康探活每 2s 一次，避免刷日志
        )
        uvicorn.Server(config).run()
    else:
        uvicorn.run(
            fastapi_app,
            host='0.0.0.0',
            port=int(os.environ.get('PORT', '8000')),
            log_level='info',
            access_log=False,
        )


def _run_check() -> int:
    if os.environ.get('TRIM_APPDEST'):
        return 0 if probe_uds(paths.socket_path()) else 1
    return 0 if probe_tcp(port=int(os.environ.get('PORT', '8000'))) else 1


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(
        level=logging.INFO,
        format='[%(asctime)s] %(levelname)s %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )
    if '--check' in argv:
        return _run_check()
    if '--serve' in argv:
        _run_server()
        return 0

    if os.environ.get('TRIM_APPDEST'):
        os.umask(0)
        paths.ensure_dirs()
        return SocketSupervisor(paths.socket_path()).run()

    _run_server()
    return 0


if __name__ == '__main__':
    sys.exit(main())
