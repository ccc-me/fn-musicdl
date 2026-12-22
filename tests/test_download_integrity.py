"""下载完整性、原子落位、队列持久化与目标路径测试。"""
import os
import time

import pytest

from tests.helpers import (
    REAL_FLAC, FakeClient, FakeSearch, FakeSong, tempdir)
from app import download_mgr, models, task_store


def wait_finished(mgr, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = mgr.history()
        if rows and rows[0]['status'] in models.FINISHED_STATUSES:
            return rows[0]
        time.sleep(0.05)
    raise AssertionError(f'等待下载结束超时：队列={mgr.list()} 历史={mgr.history()}')


def run_download(mode='ok', payload=None, song=None, store=None,
                 directory=None):
    directory = directory or tempdir()
    song = song or FakeSong()
    client = FakeClient(mode, payload)
    mgr = download_mgr.DownloadManager(
        'u', FakeSearch(client, song), store=store)
    mgr.add_from_ref('s:0', directory)
    row = wait_finished(mgr)
    return mgr, row, client, directory


def make_store(tmp=None):
    path = os.path.join(tmp or tempdir(), 'state.db')
    return task_store.TaskStore(path)


@pytest.fixture
def store():
    s = make_store()
    yield s
    s.close()


# ---------- 完整性校验 ----------

def test_success_moves_temp_to_target_and_exposes_path(store):
    mgr, row, client, directory = run_download(store=store)
    assert row['status'] == models.STATUS_SUCCESS, row
    assert row['progress'] == 100
    expected = os.path.join(directory, '测试歌手 - 测试歌.flac')
    assert row['target_path'] == expected
    assert os.path.isfile(expected)
    files = sorted(os.listdir(directory))
    assert files == ['测试歌手 - 测试歌.flac', '测试歌手 - 测试歌.lrc'], files
    assert client.seen and client.seen.startswith(
        os.path.join(directory, '.musicdl-'))
    # 结束后自动移出队列，只出现在历史中，不再与队列重复
    assert mgr.list() == []
    assert len(mgr.history()) == 1


def test_empty_result_is_failed(store):
    _, row, _, directory = run_download('empty', store=store)
    assert row['status'] == models.STATUS_FAILED
    assert row['target_path'] == ''
    assert os.listdir(directory) == []


def test_download_exception_is_failed(store):
    _, row, _, directory = run_download('raise', store=store)
    assert row['status'] == models.STATUS_FAILED
    assert 'IncompleteRead' in row['message']
    assert os.listdir(directory) == []


def test_half_truncated_flac_is_failed(store):
    _, row, _, directory = run_download(
        payload=REAL_FLAC[:len(REAL_FLAC) // 2], store=store)
    assert row['status'] == models.STATUS_FAILED, row
    assert ('不完整' in row['message'] or '解码' in row['message']), row
    assert os.listdir(directory) == []


def test_tail_truncated_flac_is_failed(store):
    _, row, _, _ = run_download(payload=REAL_FLAC[:-400], store=store)
    assert row['status'] == models.STATUS_FAILED, row


def test_tail_truncated_without_expected_size_is_failed(store):
    # HEAD 未返回 Content-Length 时，仍必须靠全量解码发现截尾
    _, row, _, _ = run_download(
        payload=REAL_FLAC[:-400], song=FakeSong(head=0), store=store)
    assert row['status'] == models.STATUS_FAILED, row


def test_corrupted_middle_bytes_is_failed(store):
    corrupt = bytearray(REAL_FLAC)
    for i in range(len(corrupt) // 2, len(corrupt)):
        corrupt[i] = 0xAA
    _, row, _, _ = run_download(payload=bytes(corrupt), store=store)
    assert row['status'] == models.STATUS_FAILED, row


def test_non_audio_payload_is_failed(store):
    # 大小达到预期（越过大小校验）但根本不是音频，必须由解码校验拦下
    payload = (b'not audio at all' * 600)[:len(REAL_FLAC)]
    _, row, _, _ = run_download(
        payload=payload, store=store)
    assert row['status'] == models.STATUS_FAILED, row
    assert ('无法解码' in row['message']
            or '没有可解码' in row['message']), row


def test_tags_growing_file_are_accepted(store):
    # musicdl 写入标签后文件变大（合法元数据），不能误判为不完整
    from mutagen.flac import FLAC

    tmp = tempdir()
    path = os.path.join(tmp, 'withtags.flac')
    with open(path, 'wb') as f:
        f.write(REAL_FLAC)
    audio = FLAC(path)
    audio['TITLE'] = ['测试']
    audio['COMMENT'] = ['x' * 50000]
    audio.save()
    with open(path, 'rb') as f:
        tagged = f.read()
    assert len(tagged) > len(REAL_FLAC)
    _, row, _, _ = run_download(payload=tagged, store=store)
    assert row['status'] == models.STATUS_SUCCESS, row


def test_trailing_junk_after_last_flac_frame_is_trimmed(store):
    # 酷我 FLAC 会在最后一个音频帧后附带数到二十几字节无效数据，文件大小
    # 与声明时长都正常，只有解码到尾部才报 invalid sync code。应自动裁掉
    # 无效尾部并保存可完整播放的文件，而不是让整首下载失败。
    from tests.helpers import REAL_FLAC

    junk = b'\x0e\x55\xff\xf0' + b'\x00' * 16
    directory = tempdir()
    _, row, _, _ = run_download(
        payload=REAL_FLAC + junk, store=store, directory=directory)
    assert row['status'] == models.STATUS_SUCCESS, row
    assert '裁掉' in row['message']
    expected = os.path.join(directory, '测试歌手 - 测试歌.flac')
    assert row['target_path'] == expected
    with open(expected, 'rb') as f:
        data = f.read()
    assert len(data) == len(REAL_FLAC)
    assert data == REAL_FLAC
    # 裁掉后必须完整可解码（不是把坏文件原样落位）
    ok, _, error = download_mgr.DownloadManager._decode_audio(expected)
    assert ok, error
    # 歌词仍随音频一起移入正式路径
    assert os.path.isfile(os.path.join(
        directory, '测试歌手 - 测试歌.lrc'))


def test_tail_truncated_flac_is_not_mistaken_for_trailing_junk(store):
    # 真截断（缺了整帧音频）不能用尾部裁剪「修好」，必须失败
    directory = tempdir()
    _, row, _, _ = run_download(payload=REAL_FLAC[:-400], store=store,
                                 directory=directory)
    assert row['status'] == models.STATUS_FAILED, row
    assert os.listdir(directory) == []


def test_replace_failure_is_failed_and_temp_cleaned(store):
    original = os.replace

    def bad_replace(src, dst):
        raise OSError('simulated replace failure')

    os.replace = bad_replace
    try:
        _, row, _, directory = run_download(store=store)
    finally:
        os.replace = original
    assert row['status'] == models.STATUS_FAILED, row
    assert '保存失败' in row['message']
    assert os.listdir(directory) == []


def test_target_name_collision_adds_suffix_and_lrc(store):
    directory = tempdir()
    stale = os.path.join(directory, '测试歌手 - 测试歌.flac')
    with open(stale, 'wb') as f:
        f.write(b'old')
    _, row, _, _ = run_download(store=store, directory=directory)
    assert row['status'] == models.STATUS_SUCCESS, row
    expected = os.path.join(directory, '测试歌手 - 测试歌 (1).flac')
    assert row['target_path'] == expected
    assert os.path.isfile(expected)
    assert os.path.isfile(os.path.join(
        directory, '测试歌手 - 测试歌 (1).lrc'))
    # 原文件未被覆盖
    with open(stale, 'rb') as f:
        assert f.read() == b'old'


def test_clean_temp_artifacts_removes_only_own_hidden_files():
    directory = tempdir()
    for name in ('.musicdl-abc.flac', '.musicdl-abc.lrc', 'keep.flac'):
        with open(os.path.join(directory, name), 'wb') as f:
            f.write(b'x')
    download_mgr.DownloadManager('u', None).clean_temp_artifacts(directory)
    assert sorted(os.listdir(directory)) == ['keep.flac']


# ---------- SQLite 持久化 ----------

def test_task_and_target_path_persisted_in_sqlite(store):
    _, row, _, _ = run_download(store=store)
    # 结束的任务自动归档（in_queue=0），历史记录里保留目标路径
    assert store.load_queue() == []
    records = store.history()
    assert len(records) == 1
    rec = records[0]
    assert rec['id'] == row['id']
    assert rec['status'] == models.STATUS_SUCCESS
    assert rec['target_path'] == row['target_path']
    assert rec['finished_at'] is not None
    assert rec['in_queue'] == 0


def test_restart_restores_history_and_marks_interrupted_failed():
    tmp = tempdir()
    db_path = os.path.join(tmp, 'state.db')
    store1 = task_store.TaskStore(db_path)
    directory = tempdir()
    # 1) 一个已完成任务
    _, done_row, _, _ = run_download(store=store1, directory=directory)
    # 2) 一个模拟上次进程崩溃时仍在下载的任务
    store1.save({
        'id': 99, 'title': '中断任务', 'artist': '歌手',
        'source': 'KuwoMusicClient', 'format': 'FLAC',
        'status': models.STATUS_DOWNLOADING, 'message': '',
        'progress': 40, 'speed': '1.0MB/s', 'download_dir': directory,
        'target_path': '', 'in_queue': 1,
        'created_at': 1.0, 'updated_at': 2.0, 'finished_at': None,
    })
    store1.close()

    # 模拟应用重启：新 manager 使用同一数据库
    store2 = task_store.TaskStore(db_path)
    try:
        mgr2 = download_mgr.DownloadManager('u', None, store=store2)
        # 重启后队列为空，已完成与中断任务都在历史中，且不重复展示
        assert mgr2.list() == []
        rows = {r['id']: r for r in mgr2.history()}
        assert rows[done_row['id']]['status'] == models.STATUS_SUCCESS
        assert rows[done_row['id']]['target_path'] == done_row['target_path']
        interrupted = rows[99]
        assert interrupted['status'] == models.STATUS_FAILED
        assert '中断' in interrupted['message']
        assert interrupted['progress'] == 0
        # 新任务 id 必须避开历史里出现过的最大 id
        with mgr2.lock:
            assert mgr2._next_id() == 100
        # 重启后的状态已落库并归档（in_queue=0）
        assert store2.load_queue() == []
        persisted = {r['id']: r for r in store2.history()}
        assert persisted[99]['status'] == models.STATUS_FAILED
        assert persisted[99]['in_queue'] == 0
    finally:
        store2.close()


def test_finished_task_is_archived_to_history_and_persists():
    tmp = tempdir()
    db_path = os.path.join(tmp, 'state.db')
    store = task_store.TaskStore(db_path)
    _, row, _, _ = run_download(store=store)
    mgr = download_mgr.DownloadManager('u', None, store=store)
    # 任务结束后自动归档：队列里没有已完成项，历史里有一条
    assert mgr.list() == []
    history = mgr.history()
    assert len(history) == 1
    assert history[0]['id'] == row['id']
    assert history[0]['target_path'] == row['target_path']
    assert store.load_queue() == []
    store.close()

    # 重启后历史仍在
    store2 = task_store.TaskStore(db_path)
    try:
        mgr2 = download_mgr.DownloadManager('u', None, store=store2)
        assert mgr2.list() == []
        assert len(mgr2.history()) == 1
        assert mgr2.history()[0]['target_path'] == row['target_path']
    finally:
        store2.close()


def test_history_trim_keeps_latest_only():
    store = task_store.TaskStore(':memory:', history_limit=3)
    for i in range(1, 7):
        store.save({
            'id': i, 'title': f't{i}', 'artist': 'a', 'source': 's',
            'format': 'FLAC', 'status': models.STATUS_SUCCESS,
            'message': 'ok', 'progress': 100, 'speed': '',
            'download_dir': '', 'target_path': f'/m/{i}.flac',
            'in_queue': 0, 'created_at': i, 'updated_at': i,
            'finished_at': float(i),
        })
    ids = [row['id'] for row in store.history(limit=100)]
    assert ids == [6, 5, 4]


def test_unavailable_database_does_not_break_queue():
    # 数据库路径不可写时退化为内存队列，不能影响下载成功
    tmp_dir = tempdir()
    bad_path = os.path.join(tmp_dir, 'no-such-dir-as-file', 'state.db')
    with open(os.path.dirname(bad_path), 'w') as f:
        f.write('x')
    store = task_store.TaskStore(bad_path)
    assert store.available is False
    mgr, row, _, _ = run_download(store=store)
    assert row['status'] == models.STATUS_SUCCESS, row
    assert row['target_path']
    assert os.path.isfile(row['target_path'])


def test_history_survives_when_database_write_fails():
    # 运行中 SQLite 写入失败时，本次结束的任务仍要在历史中可见，不能凭空消失
    store = make_store()
    store.save = lambda record: False
    mgr, row, _, _ = run_download(store=store)
    history = mgr.history()
    assert len(history) == 1
    assert history[0]['id'] == row['id']
    assert history[0]['status'] == models.STATUS_SUCCESS
    assert history[0]['target_path'] == row['target_path']
    assert mgr.list() == []
    store.close()
