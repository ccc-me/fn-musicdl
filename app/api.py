"""REST 接口（进度由前端 1s 轮询）。"""
import os
import sys
import threading
from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from . import config_manager, paths
from .version import VERSION
from .search_mgr import SearchManager
from .download_mgr import DownloadManager


class _Runtime:
    def __init__(self):
        self.config = config_manager.load_config()
        self.search_mgr = SearchManager('default')
        self.download_mgr = DownloadManager('default', self.search_mgr,
                                            self.config.get('max_concurrent', 3))
        # 旧版本可能把 musicdl 的 download_results.pkl 写进了音乐目录，启动时清理一次
        directory = self.config.get('download_dir') or config_manager.default_download_dir()
        self.download_mgr.clean_pkl_artifacts(directory)
        # 上次异常退出遗留的半截下载文件（隐藏 .musicdl-* 临时文件）也一并清理
        self.download_mgr.clean_temp_artifacts(directory)


_runtime = None
_runtime_lock = threading.Lock()


def _get_runtime() -> _Runtime:
    """单例运行时：本应用是单实例下载器，所有登录用户共享配置和队列。

    之前按 X-Trim-Userid 为每个用户创建一套 SearchManager/DownloadManager，
    会让每个用户各自保留一份 musicdl 客户端和歌曲对象，显著放大内存。
    """
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = _Runtime()
        return _runtime


router = APIRouter(prefix='/api')


class ConfigBody(BaseModel):
    download_dir: Optional[str] = None
    enabled_sources: Optional[List[str]] = None
    max_concurrent: Optional[int] = None


class SearchBody(BaseModel):
    keyword: str
    # 前端提交序号：并发/乱序到达时，用序号而不是到达顺序判断哪次搜索更新
    client_seq: Optional[int] = None


class QueueBody(BaseModel):
    ref: str


@router.get('/health')
def health():
    return {'status': 'ok', 'version': VERSION}


@router.get('/sources')
def sources():
    return [
        {'key': k, 'name': config_manager.SOURCE_NAMES.get(k, k)}
        for k in config_manager.MUSIC_SOURCES
    ]


@router.get('/config')
def get_config():
    return _get_runtime().config


@router.post('/config')
def set_config(body: ConfigBody):
    rt = _get_runtime()
    if body.download_dir is not None:
        rt.config['download_dir'] = body.download_dir.strip()
        rt.download_mgr.clean_pkl_artifacts(rt.config['download_dir'])
        rt.download_mgr.clean_temp_artifacts(rt.config['download_dir'])
    if body.enabled_sources is not None:
        rt.config['enabled_sources'] = body.enabled_sources
    if body.max_concurrent is not None:
        rt.config['max_concurrent'] = max(1, min(body.max_concurrent, 8))
        rt.download_mgr.max_concurrent = rt.config['max_concurrent']
    config_manager.save_config(rt.config)
    return rt.config


@router.post('/search')
def start_search(body: SearchBody):
    keyword = (body.keyword or '').strip()
    if not keyword:
        return {'error': '请输入歌曲/歌手'}
    rt = _get_runtime()
    search_id = rt.search_mgr.start(keyword, rt.config, body.client_seq)
    return {'search_id': search_id}


@router.get('/search/{search_id}')
def search_status(search_id: str):
    return _get_runtime().search_mgr.get(search_id) or {'error': '搜索不存在或已过期'}


@router.post('/queue')
def add_to_queue(body: QueueBody):
    rt = _get_runtime()
    directory = rt.config.get('download_dir') or config_manager.default_download_dir()
    return rt.download_mgr.add_from_ref(body.ref, directory)


@router.get('/queue')
def queue_list():
    rt = _get_runtime()
    return {'items': rt.download_mgr.list()}


@router.post('/queue/clear')
def queue_clear():
    rt = _get_runtime()
    archived = rt.download_mgr.clear_finished()
    return {'ok': True, 'archived': archived}


@router.get('/history')
def history_list(limit: int = 100):
    """下载历史：已从队列移出（清除完成项）的完成/失败记录，重启后仍保留。"""
    rt = _get_runtime()
    limit = max(1, min(int(limit or 100), 500))
    return {'items': rt.download_mgr.history(limit=limit)}


@router.post('/history/clear')
def history_clear():
    rt = _get_runtime()
    deleted = rt.download_mgr.clear_history()
    return {'ok': True, 'deleted': deleted}


def _volume_roots():
    roots = []
    try:
        for name in sorted(os.listdir('/')):
            if not (name.startswith('vol') or name.startswith('volume')):
                continue
            path = os.path.join('/', name)
            if os.path.isdir(path):
                roots.append({'name': name, 'path': path})
    except OSError:
        pass
    for path in (os.environ.get('TRIM_DATA_SHARE_PATHS') or '').split(':'):
        path = path.strip()
        if path and os.path.isdir(path):
            roots.append({'name': os.path.basename(path) or path, 'path': path})
    if not roots:
        roots.append({'name': '根目录', 'path': '/'})
    return roots


@router.get('/browse')
def browse(path: str = ''):
    """列出目录，供前端选择下载文件夹。只返回目录，不返回文件。"""
    roots = _volume_roots()
    if not path:
        return {'path': '', 'parent': '', 'entries': roots, 'roots': roots}

    path = os.path.realpath(os.path.abspath(path))
    if not os.path.isdir(path):
        return {'path': path, 'parent': '', 'entries': [], 'roots': roots,
                'error': '目录不存在或不可访问'}

    entries = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.name.startswith('.'):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=True):
                        continue
                except OSError:
                    continue
                entries.append({'name': entry.name,
                                'path': os.path.join(path, entry.name)})
    except PermissionError:
        return {'path': path, 'parent': os.path.dirname(path), 'entries': [],
                'roots': roots, 'error': '没有权限读取该目录'}
    except OSError as exc:
        return {'path': path, 'parent': os.path.dirname(path), 'entries': [],
                'roots': roots, 'error': str(exc)}

    entries.sort(key=lambda item: item['name'].lower())
    parent = os.path.dirname(path)
    if path == '/':
        parent = ''
    return {'path': path, 'parent': parent, 'entries': entries[:1000],
            'roots': roots}


@router.get('/stats')
def stats():
    """轻量诊断：当前进程内存与缓存对象数量。"""
    rt = _get_runtime()
    rss_mb = None
    try:
        with open('/proc/self/statm', 'r', encoding='ascii') as f:
            pages = int(f.read().split()[1])
        rss_mb = round(pages * os.sysconf('SC_PAGE_SIZE') / 1024 / 1024, 1)
    except (OSError, ValueError, AttributeError):
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            rss_mb = round(rss / (1024 * 1024 if sys.platform == 'darwin' else 1024), 1)
        except Exception:      # noqa: BLE001
            pass
    search_stats = rt.search_mgr.stats()
    return {
        'rss_mb': rss_mb,
        'searches': search_stats['searches'],
        'songs': search_stats['songs'],
        'queue_items': len(rt.download_mgr.items),
        'version': VERSION,
        'download_dir': rt.config.get('download_dir', ''),
        'data_dir': paths.data_dir(),
        'cache_dir': paths.cache_dir(),
    }
