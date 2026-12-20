"""数据模型（裁剪为 Web 场景所需）。"""
STATUS_PENDING = '等待中'
STATUS_DOWNLOADING = '下载中'
STATUS_SUCCESS = '完成'
STATUS_FAILED = '失败'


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
        self.status = STATUS_PENDING
        self.message = ''
        self.progress = -1
        self.speed = ''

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
        }
