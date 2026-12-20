"""搜索调度：一次只搜一首歌；并发多源汇总，并记录各音源失败原因。"""
import logging
import os
import pickle
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import mem, paths, utils

LOG = logging.getLogger('music-downloader.search')

# 保留最近几次搜索；更早的搜索结果及其歌曲对象会被释放
SEARCH_HISTORY_LIMIT = 5
# 每个音源最多保留多少条搜索结果（控制内存与前端列表长度）
SEARCH_SIZE_PER_SOURCE = 20
# 单个音源错误信息最大长度
ERROR_TEXT_LIMIT = 240


class _StreamList(list):
    """musicdl 每解析出一首有效歌曲就会 append，这里立刻回调给上层。"""

    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def append(self, item):
        super().append(item)
        try:
            self._callback(item)
        except Exception:      # noqa: BLE001
            LOG.exception('增量写入搜索结果失败')


class _NullTask:
    def __init__(self):
        self.completed = 0
        self.total = 0
        self.description = ''


class _NullProgress:
    """替代 rich.Progress，避免 musicdl 在服务端画进度条并减少对象开销。

    musicdl 的 BaseMusicClient.search 会读取 `progress.tasks[id].completed`，
    所以不能只提供空方法，需要维护最小可用的 task 状态。
    """

    def __init__(self):
        self.tasks = {}
        self._next_id = 0
        self._lock = threading.Lock()

    def add_task(self, *args, **kwargs):
        with self._lock:
            task_id = self._next_id
            self._next_id += 1
            task = _NullTask()
            task.total = int(kwargs.get('total') or 0)
            self.tasks[task_id] = task
            return task_id

    def update(self, task_id, **kwargs):
        task = self.tasks.get(task_id)
        if task is not None:
            for key, value in kwargs.items():
                if hasattr(task, key):
                    setattr(task, key, value)

    def advance(self, task_id, advance=1):
        task = self.tasks.get(task_id)
        if task is not None:
            task.completed += advance

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _pkl_cache_dir():
    path = os.path.join(paths.cache_dir(), 'musicdl-pkl')
    os.makedirs(path, exist_ok=True)
    return path


def _cleanup_pkl_cache(max_age=2 * 24 * 3600):
    """清理缓存里超过两天的 musicdl 调试 pkl。"""
    try:
        root = _pkl_cache_dir()
        now = time.time()
        for entry in os.scandir(root):
            try:
                if entry.is_file() and now - entry.stat().st_mtime > max_age:
                    os.unlink(entry.path)
            except OSError:
                pass
    except OSError:
        pass


def _save_pkl_to_cache(data, file_path, auto_sanitize=True):
    """把 musicdl 的调试 pkl 从下载目录重定向到应用缓存目录。"""
    try:
        name = os.path.basename(str(file_path)) or 'musicdl-results.pkl'
        fd, target = tempfile.mkstemp(prefix=name + '.', dir=_pkl_cache_dir())
        with os.fdopen(fd, 'wb') as fp:
            pickle.dump(data, fp)
    except Exception:      # noqa: BLE001
        pass


def _make_client(enabled_sources, work_dir):
    """惰性创建 musicdl 客户端。"""
    from musicdl import musicdl
    os.makedirs(work_dir, exist_ok=True)
    init_cfg = {
        src: {'work_dir': work_dir, 'search_size_per_source': SEARCH_SIZE_PER_SOURCE}
        for src in enabled_sources
    }
    client = musicdl.MusicClient(
        music_sources=enabled_sources,
        init_music_clients_cfg=init_cfg,
    )
    _cleanup_pkl_cache()
    for source_client in (getattr(client, 'music_clients', None) or {}).values():
        try:
            source_client._savetopkl = _save_pkl_to_cache
        except Exception:      # noqa: BLE001
            pass
    return client


def _trim_song(song):
    """丢弃搜索结果里的大字段，保留下载所需字段。

    musicdl 的 SongInfo.raw_data 可能包含完整 API 响应；多个搜索历史叠加后
    会占用大量内存。下载只依赖 download_url / headers / cookies / work_dir 等。
    """
    try:
        song.raw_data = {}
    except Exception:      # noqa: BLE001
        pass
    if getattr(song, 'download_url', None):
        try:
            song.downloaded_contents = None
        except Exception:      # noqa: BLE001
            pass


class SearchManager:
    """管理当前用户的搜索任务与结果（含 musicdl 歌曲对象，供下载复用）。"""

    def __init__(self, uid):
        self.uid = uid
        self.lock = threading.Lock()
        self.music_client = None
        self._client_build_error = None
        # 两个搜索并发首次进来时，避免各建一份 musicdl 客户端（内存翻倍，
        # 且下载时取到的 music_clients[source] 可能不是搜出该歌曲的实例）
        self._client_lock = threading.Lock()
        self.results = {}          # search_id -> {status, keyword, items, source_errors}
        self._order = []
        self._songs = {}           # (search_id, idx) -> musicdl song object
        self._client_key = None

    def _search_work_dir(self):
        # 搜索结果缓存放在应用缓存目录，不能依赖用户下载目录可写，
        # 否则默认 /downloads 不可写时 musicdl 会在保存结果阶段失败并静默返回空列表。
        path = os.path.join(paths.cache_dir(), 'musicdl')
        os.makedirs(path, exist_ok=True)
        return path

    def _get_or_build_client(self, work_dir, enabled_sources):
        key = (work_dir, tuple(sorted(enabled_sources)))
        if self.music_client is not None and self._client_key == key:
            return self.music_client
        with self._client_lock:
            # 双检：持锁期间可能已由另一个搜索线程构建完成
            if self.music_client is not None and self._client_key == key:
                return self.music_client
            self._client_build_error = None
            try:
                client = _make_client(enabled_sources, work_dir)
            except Exception as e:      # noqa: BLE001
                self._client_build_error = str(e)
                raise
            self.music_client = client
            self._client_key = key
            return self.music_client

    def start(self, keyword, cfg, client_seq=None):
        """后台搜索关键词；返回 search_id。结果按音源完成顺序增量写入。

        client_seq 是前端提交序号。并发提交时请求到达后端的顺序可能与用户
        提交顺序相反，所以用序号而不是到达顺序判断「谁更新」，避免迟到的
        旧请求把用户刚发起的新搜索取代掉。
        """
        search_id = uuid.uuid4().hex[:12]
        seq = int(client_seq or 0)
        state = {
            'id': search_id, 'keyword': keyword,
            'status': 'running', 'error': '', 'items': [], 'source_errors': {},
            'source_counts': {}, 'done_sources': [], 'total_sources': 0,
            'superseded': False, 'client_seq': seq,
        }
        with self.lock:
            superseded_by_newer = any(
                other.get('status') == 'running'
                and int(other.get('client_seq') or 0) > seq
                for other in self.results.values()
            )
            if superseded_by_newer:
                # 本次是迟到的旧请求：已有更新的搜索在跑，自己不启动
                state['superseded'] = True
            else:
                # 只取代序号更小的任务，让旧搜索在下一个检查点尽早退出，
                # 而不是把所有音源、所有分页跑完。
                for other in self.results.values():
                    if other.get('status') == 'running' \
                            and int(other.get('client_seq') or 0) < seq:
                        other['superseded'] = True
            self.results[search_id] = state
            self._order.append(search_id)
            while len(self._order) > SEARCH_HISTORY_LIMIT:
                drop = self._order.pop(0)
                self.results.pop(drop, None)
                for key in [key for key in self._songs if key[0] == drop]:
                    self._songs.pop(key, None)

        def work():
            enabled_sources = cfg.get('enabled_sources') or []

            def cancelled():
                """本搜索是否已被新的搜索取代（或历史已被挤出）。"""
                return bool(state.get('superseded')) or \
                    self.results.get(search_id) is not state

            with self.lock:
                state['total_sources'] = len(enabled_sources)
            if not enabled_sources:
                with self.lock:
                    state['status'] = 'done'
                    state['error'] = '未启用任何音乐源'
                return
            if cancelled():
                # 迟到的旧请求：不构建客户端、不发任何请求，直接收尾
                with self.lock:
                    state['status'] = 'done'
                LOG.info('搜索「%s」是迟到的请求，已被更新的搜索取代，跳过', keyword)
                return
            try:
                client = self._get_or_build_client(
                    self._search_work_dir(), enabled_sources)
                with self.lock:
                    state['total_sources'] = len(
                        getattr(client, 'music_clients', None) or enabled_sources)

                def on_song(source, song):
                    _trim_song(song)
                    with self.lock:
                        # 搜索历史已被新搜索挤掉、或已被取代时不再占用内存
                        if self.results.get(search_id) is not state:
                            return
                        if state.get('superseded'):
                            return
                        idx = len(state['items'])
                        self._songs[(search_id, idx)] = song
                        state['items'].append(
                            self._song_to_dict(search_id, idx, song))

                def on_source_done(source, count, error):
                    with self.lock:
                        if self.results.get(search_id) is not state:
                            return
                        if state.get('superseded'):
                            return
                        state['source_counts'][source] = count
                        state['done_sources'].append(source)
                        if error:
                            state['source_errors'][source] = error
                    if error:
                        LOG.warning('搜索音源 %s 失败：%s', source, error)

                self._search_sources(client, keyword, on_song, on_source_done,
                                     cancelled)
                with self.lock:
                    if self.results.get(search_id) is state:
                        state['status'] = 'done'
                        item_count = len(state['items'])
                        error_count = len(state['source_errors'])
                    else:
                        item_count, error_count = 0, 0
                    superseded = bool(state.get('superseded'))
                if superseded:
                    LOG.info('搜索「%s」已被新的搜索取代，提前结束（已收 %d 首）',
                             keyword, item_count)
                else:
                    LOG.info('搜索「%s」完成：%d 首，失败音源 %d 个',
                             keyword, item_count, error_count)
                    # 旧搜索历史刚被释放，主动归还一部分空闲内存
                    mem.release_memory()
            except Exception as e:      # noqa: BLE001
                LOG.exception('搜索「%s」失败', keyword)
                with self.lock:
                    state['status'] = 'done'
                    state['error'] = str(e) or type(e).__name__
                    superseded = bool(state.get('superseded'))
                if superseded:
                    # 被取代后的异常多半是旧请求被打断引发的，不再污染提示
                    LOG.info('搜索「%s」因被取代而中止：%s', keyword, e)

        threading.Thread(target=work, daemon=True).start()
        return search_id

    def _search_sources(self, client, keyword, on_song, on_source_done,
                        is_cancelled=None):
        """并发搜索音源，并在每解析出一首歌时立即回调。

        不调用 MusicClient.search，因为它要等所有音源、所有分页全部结束才返回。
        这里直接调用各音源的 _constructsearchurls / _search，并用 _StreamList
        在每次 append 时增量上报。musicdl 版本固定在 requirements.txt。
        """
        source_clients = getattr(client, 'music_clients', None) or {}
        sources = list(source_clients.keys())
        if not sources:
            on_source_done('*', 0, '没有可用音源')
            return

        threadings = getattr(client, 'clients_threadings', {}) or {}
        overrides = getattr(client, 'requests_overrides', {}) or {}
        rules = getattr(client, 'search_rules', {}) or {}

        def cancel_now():
            try:
                return bool(is_cancelled and is_cancelled())
            except Exception:      # noqa: BLE001
                return False

        def run_source(source):
            source_client = source_clients[source]
            source_overrides = dict(overrides.get(source, {}) or {})
            source_rule = dict(rules.get(source, {}) or {})
            workers = max(1, int(threadings.get(source, 5)))
            count = 0
            errors = []
            seen = set()
            count_lock = threading.Lock()

            def accept(song):
                nonlocal count
                # 已被新搜索取代：丢掉后续结果，尽快让旧任务结束
                if cancel_now():
                    return
                key = (
                    getattr(song, 'identifier', None),
                    getattr(song, 'song_name', None),
                    getattr(song, 'singers', None),
                )
                with count_lock:
                    if count >= SEARCH_SIZE_PER_SOURCE or key in seen:
                        return
                    seen.add(key)
                    count += 1
                on_song(source, song)

            try:
                if hasattr(source_client, '_constructsearchurls') and hasattr(source_client, '_search'):
                    search_urls = source_client._constructsearchurls(
                        keyword=keyword, rule=source_rule,
                        request_overrides=source_overrides) or []
                    if not search_urls:
                        return
                    nested = max(1, min(len(search_urls), workers))

                    def search_page(search_url):
                        if cancel_now():
                            return ''
                        progress = _NullProgress()
                        song_infos = _StreamList(accept)
                        try:
                            source_client._search(
                                keyword=keyword,
                                search_url=search_url,
                                request_overrides=dict(source_overrides),
                                song_infos=song_infos,
                                progress=progress,
                            )
                            return ''
                        except Exception as e:      # noqa: BLE001
                            return f'{type(e).__name__}: {e}'.strip()[:ERROR_TEXT_LIMIT]

                    pool = ThreadPoolExecutor(max_workers=nested)
                    try:
                        futures = [pool.submit(search_page, url) for url in search_urls]
                        for future in as_completed(futures):
                            if cancel_now():
                                break
                            try:
                                error = future.result()
                            except Exception as e:      # noqa: BLE001
                                error = f'{type(e).__name__}: {e}'.strip()[:ERROR_TEXT_LIMIT]
                            if error:
                                errors.append(error)
                    finally:
                        # 被取代时取消还没跑起来的分页，别再向音源发起新请求
                        pool.shutdown(wait=True, cancel_futures=True)
                else:
                    # 兼容旧版 musicdl：只能按音源整体返回
                    songs = source_client.search(
                        keyword=keyword,
                        num_threadings=workers,
                        request_overrides=source_overrides,
                        rule=source_rule,
                        main_process_context=_NullProgress(),
                        main_progress_id=None,
                        main_progress_lock=threading.Lock(),
                    )
                    for song in songs or []:
                        accept(song)
            except Exception as e:      # noqa: BLE001
                errors.append(f'{type(e).__name__}: {e}'.strip()[:ERROR_TEXT_LIMIT])
            finally:
                on_source_done(source, count, '; '.join(errors)[:ERROR_TEXT_LIMIT])

        with ThreadPoolExecutor(max_workers=min(len(sources), 5)) as pool:
            futures = [pool.submit(run_source, source) for source in sources]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception:      # noqa: BLE001
                    LOG.exception('音源搜索线程异常')

    def _song_to_dict(self, search_id, idx, song):
        return {
            'ref': f"{search_id}:{idx}",
            'title': getattr(song, 'song_name', '') or '未知',
            'artist': getattr(song, 'singers', '') or '-',
            'size': str(getattr(song, 'file_size', '') or '-'),
            'source': getattr(song, 'source', '') or '-',
            'format': utils.get_song_format(song),
        }

    def get(self, search_id):
        with self.lock:
            state = self.results.get(search_id)
            if state is None:
                return None
            return {
                'id': state['id'],
                'keyword': state['keyword'],
                'status': state['status'],
                'error': state['error'],
                'client_error': self._client_build_error or '',
                'items': list(state['items']),
                'source_errors': dict(state.get('source_errors') or {}),
                'source_counts': dict(state.get('source_counts') or {}),
                'done_sources': list(state.get('done_sources') or []),
                'total_sources': int(state.get('total_sources') or 0),
            }

    def get_song(self, search_id, idx):
        """按引用取回 musicdl 歌曲对象，供加入下载队列。"""
        with self.lock:
            return self._songs.get((search_id, idx))

    def stats(self):
        with self.lock:
            return {'searches': len(self.results), 'songs': len(self._songs)}
