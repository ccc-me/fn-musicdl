"""应用配置管理（存于飞牛配置目录 TRIM_PKGETC/config.json）。"""
import json
import os

from . import paths

MUSIC_SOURCES = [
    'QQMusicClient', 'KuwoMusicClient', 'MiguMusicClient',
    'KugouMusicClient', 'NeteaseMusicClient',
]
SOURCE_NAMES = {
    'QQMusicClient': 'QQ音乐', 'KuwoMusicClient': '酷我音乐',
    'MiguMusicClient': '咪咕音乐', 'KugouMusicClient': '酷狗音乐',
    'NeteaseMusicClient': '网易云音乐',
}

def default_download_dir():
    """默认下载目录：优先 data-share，其次安装向导，最后应用数据目录。"""
    shares = os.environ.get('TRIM_DATA_SHARE_PATHS') or ''
    first = shares.split(':', 1)[0].strip()
    if first and os.path.isdir(first):
        return first
    return os.environ.get('download_dir') or os.path.join(paths.data_dir(), 'downloads')


DEFAULTS = {
    # 下载目录：data-share / 安装向导 / PKGVAR/downloads
    'download_dir': default_download_dir(),
    'enabled_sources': list(MUSIC_SOURCES),
    'max_concurrent': 3,
}


def config_path():
    return os.path.join(paths.config_dir(), 'config.json')


def load_config():
    cfg = dict(DEFAULTS)
    try:
        if os.path.exists(config_path()):
            with open(config_path(), 'r', encoding='utf-8') as f:
                cfg.update(json.load(f))
    except Exception:
        pass
    if cfg.get('download_dir') == '/downloads' and not os.path.isdir('/downloads'):
        cfg['download_dir'] = DEFAULTS['download_dir']
    return cfg


def save_config(cfg):
    try:
        with open(config_path(), 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
