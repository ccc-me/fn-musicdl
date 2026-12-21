"""REST 接口测试：队列、目标路径、历史归档与清空。"""
import os
import time
import types

import pytest
from fastapi.testclient import TestClient

from tests.helpers import FakeClient, FakeSearch, FakeSong, tempdir
from app import api, download_mgr, main, models, task_store


@pytest.fixture
def runtime(tmp_path):
    """用内存数据库与假 musicdl 构建一套隔离的运行时。"""
    store = task_store.TaskStore(':memory:')
    song = FakeSong()
    client = FakeClient('ok')
    search = FakeSearch(client, song)
    directory = str(tmp_path / 'music')
    os.makedirs(directory, exist_ok=True)
    mgr = download_mgr.DownloadManager('default', search, store=store)
    rt = types.SimpleNamespace(
        config={'download_dir': directory, 'enabled_sources': ['KuwoMusicClient'],
                'max_concurrent': 3},
        search_mgr=search,
        download_mgr=mgr,
    )
    previous = api._runtime
    api._runtime = rt
    yield rt, mgr, directory, song
    api._runtime = previous
    store.close()


def wait_queue(client, timeout=20.0):
    """等待任务出现在下载历史中（结束后自动从队列移入历史）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        items = client.get('/api/history').json()['items']
        if items and items[0]['status'] in models.FINISHED_STATUSES:
            return items[0]
        time.sleep(0.05)
    raise AssertionError('等待下载完成超时')


def test_health_reports_version():
    with TestClient(main.app) as client:
        body = client.get('/api/health').json()
    assert body['status'] == 'ok'
    assert body['version']


def test_queue_item_exposes_target_path_and_auto_archives_to_history(runtime):
    rt, mgr, directory, song = runtime
    with TestClient(main.app) as client:
        res = client.post('/api/queue', json={'ref': 's:0'})
        assert res.status_code == 200
        assert res.json()['ok'] is True
        row = wait_queue(client)
        expected = os.path.join(directory, '测试歌手 - 测试歌.flac')
        assert row['status'] == models.STATUS_SUCCESS
        assert row['target_path'] == expected
        assert os.path.isfile(expected)

        # 任务结束后队列里不再保留已完成项，历史中只有一条（不重复）
        assert client.get('/api/queue').json()['items'] == []
        history = client.get('/api/history').json()['items']
        assert len(history) == 1
        assert history[0]['id'] == row['id']
        assert history[0]['target_path'] == expected

        # 清空历史
        res = client.post('/api/history/clear')
        assert res.json()['deleted'] == 1
        assert client.get('/api/history').json()['items'] == []


def test_history_can_be_cleared_without_touching_queue(runtime):
    rt, mgr, directory, song = runtime
    with TestClient(main.app) as client:
        client.post('/api/queue', json={'ref': 's:0'})
        row = wait_queue(client)
        # 清除历史只删已归档记录，不影响队列与后续任务
        assert client.post('/api/history/clear').json()['deleted'] == 1
        assert client.get('/api/history').json()['items'] == []
        assert client.get('/api/queue').json()['items'] == []
        # 历史清空后，新任务仍可正常加入并完成
        client.post('/api/queue', json={'ref': 's:0'})
        row2 = wait_queue(client)
        assert row2['id'] != row['id']
        assert row2['status'] == models.STATUS_SUCCESS
        assert row2['target_path']
        # 新完成的任务自动进入历史，清空后为 0
        assert client.post('/api/history/clear').json()['deleted'] == 1
        assert client.get('/api/history').json()['items'] == []


def test_queue_add_rejects_invalid_ref(runtime):
    rt, mgr, directory, song = runtime
    with TestClient(main.app) as client:
        res = client.post('/api/queue', json={'ref': 'bad'})
        assert res.json() == {'error': '无效引用'}
