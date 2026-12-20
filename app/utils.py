"""工具函数（复用原桌面版逻辑，裁剪掉自动选优/歌词打分）。"""
import re
import os


def format_speed(bps):
    """将字节/秒格式化为人类可读网速. """
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f}MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.1f}KB/s"
    return f"{bps:.0f}B/s"


def parse_file_size_str(file_size_str):
    """解析文件大小字符串为字节数. """
    if not file_size_str:
        return 0
    try:
        s = str(file_size_str).strip().upper()
        if 'MB' in s:
            return int(float(s.replace('MB', '').strip()) * 1024 * 1024)
        if 'KB' in s:
            return int(float(s.replace('KB', '').strip()) * 1024)
        if 'GB' in s:
            return int(float(s.replace('GB', '').strip()) * 1024 ** 3)
        return int(float(s))
    except Exception:
        return 0


def get_song_format(song):
    """获取歌曲文件格式. """
    for attr in ('ext', 'file_type', 'format', 'suffix'):
        val = getattr(song, attr, None)
        if val:
            return str(val).upper()
    savepath = getattr(song, 'savepath', '') or ''
    if not savepath:
        try:
            savepath = getattr(song, 'save_path', '') or ''
        except Exception:      # noqa: BLE001
            savepath = ''
    if not savepath:
        savepath = getattr(song, 'url', '') or ''
    if savepath:
        ext = os.path.splitext(str(savepath))[1]
        if ext:
            return ext.lstrip('.').upper()
    return '未知'


def sanitize_filename(filename):
    """清理文件名中的非法字符. """
    filename = re.sub(r'[<>"/\\|?*\x00-\x1f]', '', str(filename)).strip()
    return filename or '未知歌曲'


def build_download_filename(song):
    """按「歌手 - 歌名.扩展名」生成下载文件名。"""
    title = getattr(song, 'song_name', '') or getattr(song, 'title', '') or '未知歌曲'
    artist = getattr(song, 'singers', '') or getattr(song, 'artist', '') or ''
    if isinstance(artist, (list, tuple)):
        artist = ', '.join(str(item) for item in artist if item)
    artist = str(artist).strip()
    if artist in ('-', '未知', 'None'):
        artist = ''
    title = str(title).strip()
    base = f'{artist} - {title}' if artist else title
    base = sanitize_filename(base)[:80].rstrip(' .')
    ext = str(get_song_format(song) or '').lower()
    if not ext or ext == '未知':
        ext = 'mp3'
    return f'{base}.{ext}'


def parse_song_line(line):
    """解析输入行，返回 (title, artist)。"""
    line = (line or '').strip()
    if not line:
        return None, None
    parts = re.split(r'[-–—_]', line, maxsplit=1)
    if len(parts) == 2:
        return parts[1].strip(), parts[0].strip()
    return line, None
