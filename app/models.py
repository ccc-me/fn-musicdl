"""数据模型（裁剪为 Web 场景所需）。"""
import time

STATUS_PENDING = '等待中'
STATUS_DOWNLOADING = '下载中'
STATUS_SUCCESS = '完成'
STATUS_FAILED = '失败'

# 未结束的状态（重启后无法续传，会标记为失败）
ACTIVE_STATUSES = (STATUS_PENDING, STATUS_DOWNLOADING)
# 已结束的状态（可持久化为历史记录）
FINISHED_STATUSES = (STATUS_SUCCESS, STATUS_FAILED)


class DownloadItem:
    """一个下载任务。song 为 musicdl 歌曲对象（仅进程内存持有）。"""

    def __init__(self, title, artist, source, fmt, song):
        self.id = None
        self.title = title
        self.artist = artist
        self.source = source
        self.format = fmt
        self.song = song
        self.download_dir = ''
        self.target_path = ''
        self.status = STATUS_PENDING
        self.message = ''
        self.progress = -1
        self.speed = ''
        now = time.time()
        self.created_at = now
        self.updated_at = now
        self.finished_at = None
        # True=仍在下载队列；False=已归档到下载历史
        self.in_queue = True

    def display_name(self):
        return f"{self.artist} - {self.title}" if self.artist else self.title

    def to_dict(self):
        return {
            'id': self.id,
            'title': self.title,
            'artist': self.artist or '-',
            'source': self.source or '-',
            'format': self.format or '-',
            'status': self.status,
            'message': self.message,
            'progress': self.progress,
            'speed': self.speed,
            'target_path': self.target_path or '',
        }

    def to_record(self):
        """转为 SQLite 记录（不含 musicdl 的 song 对象）。"""
        return {
            'id': self.id,
            'title': self.title or '',
            'artist': self.artist or '',
            'source': self.source or '',
            'format': self.format or '',
            'status': self.status,
            'message': self.message or '',
            'progress': max(0, int(self.progress or 0)),
            'speed': self.speed or '',
            'download_dir': self.download_dir or '',
            'target_path': self.target_path or '',
            'created_at': float(self.created_at or 0),
            'updated_at': float(self.updated_at or self.created_at or 0),
            'finished_at': self.finished_at,
            'in_queue': 1 if self.in_queue else 0,
        }

    @classmethod
    def from_record(cls, record):
        """从 SQLite 记录恢复任务；重启后没有 song 对象，不能自动续传。"""
        item = cls(
            title=record.get('title') or '未知',
            artist=record.get('artist') or '',
            source=record.get('source') or '',
            fmt=record.get('format') or '',
            song=None,
        )
        item.id = record.get('id')
        item.download_dir = record.get('download_dir') or ''
        item.target_path = record.get('target_path') or ''
        item.status = record.get('status') or STATUS_FAILED
        item.message = record.get('message') or ''
        item.progress = int(record.get('progress') or 0)
        item.speed = ''
        item.created_at = float(record.get('created_at') or 0)
        item.updated_at = float(record.get('updated_at') or item.created_at)
        item.finished_at = record.get('finished_at')
        item.in_queue = bool(record.get('in_queue', 1))
        return item
