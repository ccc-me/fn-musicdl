"""下载队列与历史记录的 SQLite 持久化。

数据库默认位于应用数据目录（`TRIM_PKGVAR/state.db`），随应用卸载一起回收。
设计约束：
- 写入失败只记录日志，不能影响正在进行的下载与界面展示；
- `in_queue=1` 表示当前队列（本轮启动后加入或上次中断遗留的任务），
  `in_queue=0` 表示已归档到「下载历史」；
- 历史只保留最近若干条（默认 500），避免数据库无限增长；
- 队列里的未结束任务无法跨进程续传（musicdl 歌曲对象只在内存中），
  由 DownloadManager 在启动时统一标记为失败并提示重新搜索。
"""
import logging
import os
import sqlite3
import threading

from . import models, paths

LOG = logging.getLogger('music-downloader.store')

SCHEMA_VERSION = 1
HISTORY_LIMIT = 500

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY,
    title        TEXT    NOT NULL DEFAULT '',
    artist       TEXT    NOT NULL DEFAULT '',
    source       TEXT    NOT NULL DEFAULT '',
    format       TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT '',
    message      TEXT    NOT NULL DEFAULT '',
    progress     INTEGER NOT NULL DEFAULT 0,
    speed        TEXT    NOT NULL DEFAULT '',
    download_dir TEXT    NOT NULL DEFAULT '',
    target_path  TEXT    NOT NULL DEFAULT '',
    in_queue     INTEGER NOT NULL DEFAULT 1,
    created_at   REAL    NOT NULL DEFAULT 0,
    updated_at   REAL    NOT NULL DEFAULT 0,
    finished_at  REAL
)
"""

_TASK_COLUMNS = (
    'id', 'title', 'artist', 'source', 'format', 'status', 'message',
    'progress', 'speed', 'download_dir', 'target_path', 'in_queue',
    'created_at', 'updated_at', 'finished_at',
)

_INSERT_SQL = (
    'INSERT INTO tasks ({cols}) VALUES ({marks}) '
    'ON CONFLICT(id) DO UPDATE SET {updates}'
).format(
    cols=', '.join(_TASK_COLUMNS),
    marks=', '.join('?' for _ in _TASK_COLUMNS),
    updates=', '.join(f'{col}=excluded.{col}' for col in _TASK_COLUMNS if col != 'id'),
)


class TaskStore:
    """线程安全的 SQLite 任务存储；不可用时退化为禁用，不抛出到调用方。"""

    def __init__(self, path=None, history_limit=HISTORY_LIMIT):
        self.path = path or paths.state_db_path()
        self.history_limit = history_limit
        self._lock = threading.Lock()
        self._conn = None
        self._connect()

    # ---------- 初始化 ----------

    def _connect(self):
        try:
            if self.path != ':memory:':
                os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                            exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=5,
                                   check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute('PRAGMA journal_mode=WAL')
            except sqlite3.Error:
                pass
            self._init_schema(conn)
            self._conn = conn
        except (sqlite3.Error, OSError) as exc:
            LOG.warning('无法打开任务数据库 %s：%s（队列仅保存在内存中）',
                        self.path, exc)
            self._conn = None

    @staticmethod
    def _init_schema(conn):
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version < SCHEMA_VERSION:
            conn.execute(_CREATE_TABLE)
            conn.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
            conn.commit()

    @property
    def available(self):
        return self._conn is not None

    # ---------- 基础操作 ----------

    def save(self, record):
        """插入或更新一条任务记录；返回是否写入成功。"""
        if self._conn is None:
            return False
        values = []
        for col in _TASK_COLUMNS:
            value = record.get(col)
            if col in ('progress', 'in_queue'):
                value = int(value if value is not None else 0)
            elif col in ('created_at', 'updated_at'):
                value = float(value or 0)
            elif col == 'finished_at':
                value = float(value) if value is not None else None
            elif col == 'id':
                value = int(value) if value is not None else None
            elif value is None:
                value = ''
            values.append(value)
        with self._lock:
            try:
                self._conn.execute(_INSERT_SQL, values)
                if (record.get('in_queue') in (0, False)
                        and record.get('status') in models.FINISHED_STATUSES):
                    self._trim_locked()
                self._conn.commit()
                return True
            except sqlite3.Error as exc:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
                LOG.warning('写入任务记录失败 id=%s：%s',
                            record.get('id'), exc)
                return False

    def load_queue(self):
        """返回队列中的全部记录（in_queue=1），按 id 升序。"""
        if self._conn is None:
            return []
        with self._lock:
            try:
                rows = self._conn.execute(
                    'SELECT * FROM tasks WHERE in_queue=1 ORDER BY id ASC'
                ).fetchall()
                return [dict(row) for row in rows]
            except sqlite3.Error as exc:
                LOG.warning('读取队列记录失败：%s', exc)
                return []

    def history(self, limit=100):
        """返回已归档的下载历史（最新在前）。"""
        if self._conn is None:
            return []
        with self._lock:
            try:
                rows = self._conn.execute(
                    'SELECT * FROM tasks WHERE in_queue=0 AND status IN (?, ?) '
                    'ORDER BY COALESCE(finished_at, 0) DESC, id DESC LIMIT ?',
                    (models.STATUS_SUCCESS, models.STATUS_FAILED, int(limit))
                ).fetchall()
                return [dict(row) for row in rows]
            except sqlite3.Error as exc:
                LOG.warning('读取历史记录失败：%s', exc)
                return []

    def max_id(self):
        """返回 tasks 表中最大的任务 id（包含历史记录，避免新任务 id 冲突）。"""
        if self._conn is None:
            return 0
        with self._lock:
            try:
                row = self._conn.execute(
                    'SELECT COALESCE(MAX(id), 0) FROM tasks').fetchone()
                return int(row[0] or 0)
            except sqlite3.Error as exc:
                LOG.warning('读取最大任务 id 失败：%s', exc)
                return 0

    def archive(self, ids=None):
        """把已结束的队列任务移入历史（in_queue=0）。

        ids 为空时归档所有已结束的队列任务；返回归档条数。
        """
        if self._conn is None:
            return 0
        with self._lock:
            try:
                if ids is None:
                    cur = self._conn.execute(
                        'UPDATE tasks SET in_queue=0 WHERE in_queue=1 '
                        'AND status IN (?, ?)', models.FINISHED_STATUSES)
                else:
                    ids = [int(i) for i in ids]
                    if not ids:
                        return 0
                    marks = ', '.join('?' for _ in ids)
                    cur = self._conn.execute(
                        'UPDATE tasks SET in_queue=0 WHERE in_queue=1 '
                        f'AND status IN (?, ?) AND id IN ({marks})',
                        (*models.FINISHED_STATUSES, *ids))
                self._trim_locked()
                self._conn.commit()
                return cur.rowcount
            except sqlite3.Error as exc:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
                LOG.warning('归档历史记录失败：%s', exc)
                return 0

    def clear_history(self):
        """清空下载历史（只删已归档记录，不影响队列）；返回删除条数。"""
        if self._conn is None:
            return 0
        with self._lock:
            try:
                cur = self._conn.execute(
                    'DELETE FROM tasks WHERE in_queue=0 AND status IN (?, ?)',
                    models.FINISHED_STATUSES)
                self._conn.commit()
                return cur.rowcount
            except sqlite3.Error as exc:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
                LOG.warning('清空历史记录失败：%s', exc)
                return 0

    def _trim_locked(self):
        limit = self.history_limit
        if not limit or limit <= 0:
            return
        self._conn.execute(
            'DELETE FROM tasks WHERE in_queue=0 AND status IN (?, ?) AND id NOT IN ('
            '  SELECT id FROM tasks WHERE in_queue=0 AND status IN (?, ?)'
            '  ORDER BY COALESCE(finished_at, 0) DESC, id DESC LIMIT ?'
            ')',
            (models.STATUS_SUCCESS, models.STATUS_FAILED,
             models.STATUS_SUCCESS, models.STATUS_FAILED, int(limit)))

    def close(self):
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
