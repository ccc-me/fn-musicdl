"""飞牛(fnOS) 数据目录解析。

优先使用飞牛环境变量：
  TRIM_PKGETC   配置目录
  TRIM_PKGVAR   运行时数据目录
  TRIM_PKGTMP   临时目录
  TRIM_APPDEST  已安装 target 目录（统一网关 socket 所在）
所有应用自身数据只落在这些目录之下，卸载时随应用一并回收。
"""
import os

# 本地开发（未注入 fnOS TRIM_* 变量）时使用用户目录，避免写 /data
_DEV_ROOT = os.path.join(os.path.expanduser('~'), '.music-downloader')


def _env(name, default, legacy=None):
    val = os.environ.get(name)
    if not val and legacy:
        # 兼容旧版本脚本使用过的变量名
        val = os.environ.get(legacy)
    return (val or default).strip().rstrip('/') or default


def config_dir():
    return _env('TRIM_PKGETC', os.path.join(_DEV_ROOT, 'config'))


def data_dir():
    return _env('TRIM_PKGVAR', os.path.join(_DEV_ROOT, 'runtime'),
                legacy='TRIM_PKVAR')


def cache_dir():
    return _env('TRIM_PKGTMP', os.path.join(data_dir(), 'cache'))


def log_dir():
    return os.path.join(data_dir(), 'logs')


def state_db_path():
    """下载队列与历史记录的 SQLite 数据库（位于应用数据目录）。"""
    return os.path.join(data_dir(), 'state.db')


def socket_path():
    """统一网关 socket 文件（应用 target 目录下）。"""
    return os.path.join(_env('TRIM_APPDEST', '/tmp/appdest'), 'app.sock')


def downloads_dir():
    return os.path.join(data_dir(), 'downloads')


def ensure_dirs():
    for d in (config_dir(), data_dir(), cache_dir(), log_dir(), downloads_dir()):
        os.makedirs(d, exist_ok=True)
