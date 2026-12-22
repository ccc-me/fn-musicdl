"""测试公共夹具：不访问网络，不触碰真实音乐库 / 应用数据目录。"""
import io
import os
import sys
import tempfile
import types

import av

# 确保从仓库根目录导入 app（不依赖安装）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def make_flac(seconds=2.0, rate=44100, channels=1):
    """用 PyAV 生成一段真实可解码的 FLAC，返回字节。"""
    buf = io.BytesIO()
    with av.open(buf, 'w', format='flac') as oc:
        st = oc.add_stream(
            'flac', rate=rate,
            layout='mono' if channels == 1 else 'stereo')
        n = int(rate * seconds)
        frame = av.AudioFrame(
            format='s16', layout='mono' if channels == 1 else 'stereo',
            samples=n)
        frame.sample_rate = rate
        frame.pts = 0
        import array
        arr = array.array('h', [0] * (n * channels))
        frame.planes[0].update(arr.tobytes())
        for packet in st.encode(frame):
            oc.mux(packet)
        for packet in st.encode(None):
            oc.mux(packet)
    return buf.getvalue()


REAL_FLAC = make_flac()


class FakeSong:
    def __init__(self, title='测试歌', singers='测试歌手', ext='flac',
                 duration_s=2, head=None):
        self.song_name = title
        self.singers = singers
        self.ext = ext
        self.source = 'KuwoMusicClient'
        self.file_size = '1.00 MB'
        self.duration_s = duration_s
        self.download_url_status = (
            {} if head == 0
            else {'file_size_bytes': len(REAL_FLAC) if head is None else head})
        self._save_path = None
        self.work_dir = None

    @property
    def save_path(self):
        return self._save_path


class FakeClient:
    def __init__(self, mode='ok', payload=None):
        self.mode = mode
        self.payload = payload if payload is not None else REAL_FLAC
        self.seen = None

    def download(self, songs, num_threadings=1):
        song = songs[0]
        p = song.save_path
        self.seen = p
        with open(p, 'wb') as f:
            f.write(self.payload)
        with open(os.path.splitext(p)[0] + '.lrc', 'w',
                  encoding='utf-8') as f:
            f.write('[00:00.000] lyric')
        if self.mode == 'empty':
            return []
        if self.mode == 'raise':
            raise RuntimeError('Connection broken: IncompleteRead')
        return [song]


class FakeSearch:
    def __init__(self, client, song):
        self.music_client = types.SimpleNamespace(
            music_clients={'KuwoMusicClient': client})
        self.song = song

    def get_song(self, sid, idx):
        return self.song


# 本进程创建的测试临时目录；pytest_sessionfinish 时统一清理
TEMP_DIRS = []


def tempdir(prefix='musicdl-test-'):
    """在 TMPDIR 下建临时目录，会话结束时由 conftest 统一清理。"""
    path = tempfile.mkdtemp(prefix=prefix)
    TEMP_DIRS.append(path)
    return path
