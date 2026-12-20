"""下载队列与并发管理（线程池，进度写入任务对象供轮询）。"""
import itertools
import logging
import os
import time
import threading
import uuid

from . import mem, models, utils

LOG = logging.getLogger('music-downloader.download')


class DownloadManager:
    """管理一个用户的下载队列。"""

    def __init__(self, uid, search_mgr, max_concurrent=3):
        self.uid = uid
        self.search_mgr = search_mgr
        self.max_concurrent = max_concurrent
        self.items = []
        self.lock = threading.Lock()
        self._ids = itertools.count(1)
        self._reserved_paths = set()
        self._schedule_notify = threading.Condition(self.lock)

    # ---------- 队列 API ----------

    def add_from_ref(self, ref, download_dir):
        """按搜索结果引用加入队列，返回新任务 dict 或错误字符串。"""
        try:
            search_id, idx = ref.split(':', 1)
            idx = int(idx)
        except Exception:
            return {'error': '无效引用'}
        song = self.search_mgr.get_song(search_id, idx)
        if song is None:
            return {'error': '歌曲已失效，请重新搜索'}
        directory = (download_dir or '').strip()
        if not directory:
            return {'error': '请先在设置中选择下载目录'}
        try:
            os.makedirs(directory, exist_ok=True)
            probe = os.path.join(directory, '.music-downloader-write-test')
            with open(probe, 'wb') as f:
                f.write(b'ok')
            os.unlink(probe)
        except OSError as exc:
            return {'error': f'下载目录不可写：{directory}（{exc.strerror or exc}）'}
        self.clean_pkl_artifacts(directory)
        self.clean_temp_artifacts(directory)
        source = getattr(song, 'source', '') or ''
        item = models.DownloadItem(
            title=getattr(song, 'song_name', '') or '未知',
            artist=getattr(song, 'singers', '') or '',
            source=source,
            fmt=utils.get_song_format(song),
            song=song,
        )
        item.download_dir = directory
        with self.lock:
            item.id = next(self._ids)
            self.items.append(item)
            self._schedule_notify.notify_all()
        self._ensure_worker()
        return {'ok': True, 'item': item.to_dict()}

    def clear_finished(self):
        with self.lock:
            self.items = [i for i in self.items
                          if i.status in (models.STATUS_PENDING, models.STATUS_DOWNLOADING)]

    def list(self):
        with self.lock:
            return [i.to_dict() for i in self.items]

    # ---------- 调度 ----------

    def _ensure_worker(self):
        with self.lock:
            if getattr(self, '_scheduler', None) and self._scheduler.is_alive():
                return
        self._scheduler = threading.Thread(
            target=self._scheduler_loop, daemon=True)
        self._scheduler.start()

    def _pending(self):
        return [i for i in self.items
                if i.status in (models.STATUS_PENDING, models.STATUS_DOWNLOADING)]

    def _running(self):
        return [i for i in self.items if i.status == models.STATUS_DOWNLOADING]

    def _scheduler_loop(self):
        while True:
            with self.lock:
                pending = [i for i in self._pending()
                           if i.status == models.STATUS_PENDING]
                if not pending:
                    self._schedule_notify.wait(timeout=30)
                    continue
                if len(self._running()) >= self.max_concurrent:
                    self._schedule_notify.wait(timeout=5)
                    continue
                item = pending[0]
                item.status = models.STATUS_DOWNLOADING
            threading.Thread(
                target=self._run_item, args=(item, item.download_dir), daemon=True).start()

    @staticmethod
    def clean_pkl_artifacts(directory):
        """清理旧版本 musicdl 可能在下载目录留下的 pkl 文件。"""
        if not directory:
            return
        for name in ('download_results.pkl', 'search_results.pkl'):
            path = os.path.join(directory, name)
            try:
                if os.path.isfile(path):
                    os.unlink(path)
            except OSError:
                pass

    def clean_temp_artifacts(self, directory):
        """清理上次异常退出遗留的隐藏临时文件（仅本应用的 .musicdl-* 文件）。

        跳过当前队列正在下载的临时文件，避免误删进行中的下载。
        """
        if not directory or not os.path.isdir(directory):
            return
        with self.lock:
            reserved = set(self._reserved_paths)
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if not entry.name.startswith('.musicdl-'):
                        continue
                    if entry.path in reserved:
                        continue
                    try:
                        if entry.is_file(follow_symlinks=False):
                            os.unlink(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass

    @staticmethod
    def _cleanup_temp_paths(temp_path):
        """删除下载临时产物（音频、歌词、备份）。"""
        if not temp_path:
            return
        for path in (temp_path, os.path.splitext(temp_path)[0] + '.lrc',
                     temp_path + '.bak'):
            try:
                if os.path.isfile(path):
                    os.unlink(path)
            except OSError as exc:
                LOG.warning('清理临时文件失败 %s：%s', path, exc)

    @staticmethod
    def _expected_size_bytes(song):
        """下载前记录的 Content-Length；用于完整性交叉校验。"""
        status = getattr(song, 'download_url_status', None)
        if isinstance(status, dict):
            try:
                value = int(status.get('file_size_bytes') or 0)
                if value > 0:
                    return value
            except (TypeError, ValueError):
                pass
        try:
            value = int(getattr(song, 'file_size_bytes', 0) or 0)
            if value > 0:
                return value
        except (TypeError, ValueError):
            pass
        return 0

    @staticmethod
    def _verify_audio_complete(path, expected_bytes=0, expected_duration=0):
        """校验下载文件完整：大小、全量解码和时长一致性。

        返回 (ok, message)。完整解码能发现 FLAC 截断、尾部坏帧、MP3 截断等
        「非空但播不完」的半截文件；仅检查存在与非空是不够的。
        """
        try:
            size = os.path.getsize(path)
        except OSError as exc:
            return False, f'下载失败（无法读取临时文件：{exc.strerror or exc}）'
        if size <= 0:
            return False, '下载失败（文件为空）'
        if expected_bytes and expected_bytes > 0 and size < expected_bytes * 0.98:
            return False, (f'下载不完整（实际 {size} 字节，'
                           f'预期约 {expected_bytes} 字节）')
        try:
            import av
        except Exception as exc:      # noqa: BLE001
            # 完整性校验依赖 PyAV（已写入 requirements.txt）；缺依赖时按失败处理，
            # 不能退化成只查大小而放过尾部坏帧/截断文件。
            return False, (f'下载失败（无法校验文件完整性：缺少 PyAV，'
                           f'{type(exc).__name__}: {exc}）')
        try:
            container = av.open(path)
        except Exception as exc:      # noqa: BLE001
            return False, f'下载文件无法解码：{type(exc).__name__}: {exc}'
        try:
            if not container.streams.audio:
                return False, '下载文件不包含音频流'
            stream = container.streams.audio[0]
            decoded = 0.0
            frames = 0
            try:
                for frame in container.decode(stream):
                    frames += 1
                    rate = (getattr(frame, 'sample_rate', None)
                            or getattr(stream.codec_context, 'sample_rate', 0))
                    samples = getattr(frame, 'samples', 0) or 0
                    if rate and samples:
                        decoded += samples / float(rate)
                    elif frame.duration and frame.time_base:
                        decoded += float(frame.duration * frame.time_base)
            except Exception as exc:      # noqa: BLE001
                return False, (f'下载文件解码中断（已解 {frames} 帧、'
                               f'{decoded:.1f} 秒）：{type(exc).__name__}: {exc}')
            if frames == 0 or decoded <= 0:
                return False, '下载文件没有可解码的音频数据'
            declared = 0.0
            if container.duration:
                declared = float(container.duration) / 1_000_000
            if not declared and stream.duration and stream.time_base:
                declared = float(stream.duration * stream.time_base)
            if not declared and expected_duration:
                declared = float(expected_duration)
            if declared > 1.0:
                # 正常文件解码时长与容器声明时长一致；留出余量兼容 VBR MP3
                # 估算时长等格式差异，同时仍能发现截断（例如缺 60 秒）。
                tolerance = max(0.5, min(2.0, declared * 0.005))
                if decoded < declared - tolerance:
                    return False, (f'下载不完整（可解码 {decoded:.1f} 秒，'
                                   f'应为 {declared:.1f} 秒）')
            return True, ''
        finally:
            container.close()

    @staticmethod
    def _commit_download(temp_path, target_path, expected_bytes=0,
                         expected_duration=0):
        """校验临时文件并原子替换为正式文件，成功后才允许标记完成。"""
        if not os.path.isfile(temp_path):
            return False, '下载失败（未生成完整文件）'
        ok, message = DownloadManager._verify_audio_complete(
            temp_path, expected_bytes, expected_duration)
        if not ok:
            return False, message
        try:
            os.replace(temp_path, target_path)
        except OSError as exc:
            return False, f'保存失败：{exc.strerror or exc}'
        # musicdl 按临时文件名保存歌词；正式音频落位后再移动同名 .lrc
        temp_lrc = os.path.splitext(temp_path)[0] + '.lrc'
        target_lrc = os.path.splitext(target_path)[0] + '.lrc'
        if os.path.isfile(temp_lrc):
            try:
                if os.path.exists(target_lrc):
                    os.unlink(temp_lrc)
                else:
                    os.replace(temp_lrc, target_lrc)
            except OSError as exc:
                LOG.warning('歌词重命名失败 %s -> %s：%s',
                            temp_lrc, target_lrc, exc)
        return True, '下载成功'

    def _unique_path(self, directory, filename):
        """在下载目录内生成不冲突的目标路径（调用方需持有 self.lock）。"""
        base, ext = os.path.splitext(filename)
        candidate = os.path.join(directory, filename)
        index = 1
        while os.path.exists(candidate) or candidate in self._reserved_paths:
            candidate = os.path.join(directory, f'{base} ({index}){ext}')
            index += 1
        return candidate

    # ---------- 单个下载（沿用原桌面版实现） ----------

    def _run_item(self, item, download_dir):
        top = self.search_mgr.music_client
        source = item.source
        if top is None or source not in top.music_clients:
            item.status = models.STATUS_FAILED
            item.message = f'来源 {source} 不可用'
            item.speed = ''
            item.song = None
            with self.lock:
                self._schedule_notify.notify_all()
            return
        client = top.music_clients[source]
        song = item.song
        song.work_dir = download_dir
        song._save_path = None

        expected_bytes = self._expected_size_bytes(song)
        total_bytes = utils.parse_file_size_str(getattr(song, 'file_size', ''))
        if expected_bytes and not total_bytes:
            total_bytes = expected_bytes
        filename = utils.build_download_filename(song)
        ext = os.path.splitext(filename)[1] or '.mp3'
        temp_path = os.path.join(
            download_dir, f'.musicdl-{uuid.uuid4().hex[:12]}{ext}')
        with self.lock:
            target_path = self._unique_path(download_dir, filename)
            self._reserved_paths.add(target_path)
        # musicdl 新版通过 save_path 属性决定落盘路径，旧版可能用 savepath
        try:
            song._save_path = temp_path
            # song.save_path 可能做路径合法化/解析，读取实际写入路径
            actual_temp = getattr(song, 'save_path', None)
            if isinstance(actual_temp, str) and actual_temp:
                temp_path = actual_temp
        except Exception:      # noqa: BLE001
            pass
        with self.lock:
            self._reserved_paths.add(temp_path)
        try:
            if hasattr(song, 'savepath'):
                song.savepath = temp_path
        except Exception:      # noqa: BLE001
            pass

        result = {}

        def do_download():
            try:
                result['data'] = client.download([song], num_threadings=1)
            except Exception as e:      # noqa: BLE001
                result['error'] = e

        t = threading.Thread(target=do_download, daemon=True)
        t.start()

        last_size = os.path.getsize(temp_path) if os.path.exists(temp_path) else 0
        last_time = time.time()
        while t.is_alive():
            time.sleep(0.3)
            cur = os.path.getsize(temp_path) if os.path.exists(temp_path) else 0
            now = time.time()
            elapsed = now - last_time
            if elapsed > 0 and cur > 0:
                speed = (cur - last_size) / elapsed
                item.speed = utils.format_speed(speed)
                if total_bytes > 0:
                    item.progress = min(int(cur / total_bytes * 100), 99)
            last_size, last_time = cur, now

        # 等待下载线程真正结束：歌曲文件可能较慢，不能因为固定超时误判失败
        t.join()
        # 双保险：即使 musicdl 版本没有走 _savetopkl 覆盖，也要清掉下载目录里的 pkl
        self.clean_pkl_artifacts(download_dir)
        failure = None
        if isinstance(result.get('error'), Exception):
            failure = str(result['error'])
        elif not result.get('data'):
            failure = '下载失败（未生成完整文件）'
        else:
            # 下载期间目标名可能被外部占用，提交前重新确认一次不覆盖已有文件
            with self.lock:
                if os.path.exists(target_path):
                    self._reserved_paths.discard(target_path)
                    target_path = self._unique_path(download_dir, filename)
                    self._reserved_paths.add(target_path)
            ok, message = self._commit_download(
                temp_path, target_path, expected_bytes,
                getattr(song, 'duration_s', 0) or 0)
            if ok:
                item.status = models.STATUS_SUCCESS
                item.message = message
                item.progress = 100
            else:
                failure = message
        if failure is not None:
            LOG.warning('下载失败 %s：%s', filename, failure)
            self._cleanup_temp_paths(temp_path)
            item.status = models.STATUS_FAILED
            item.message = failure
        item.progress = item.progress if item.progress >= 0 else 0
        item.speed = ''
        # 完成后释放 musicdl SongInfo（含搜索原始响应），队列只保留展示字段
        item.song = None
        with self.lock:
            self._reserved_paths.discard(target_path)
            self._reserved_paths.discard(temp_path)
            self._schedule_notify.notify_all()
        mem.release_memory()
