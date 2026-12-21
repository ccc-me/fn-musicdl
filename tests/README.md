# 测试说明

测试使用标准库 `unittest`/`pytest` + 假 musicdl 客户端，不访问网络，也不读写真实音乐库和 fnOS 应用数据目录。

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

覆盖范围：

- 下载完整性：截半、截尾、中间坏字节、非音频内容、标签变大、`os.replace` 失败、重名追加 `(1)`；
- 落位后目标路径：`/api/queue` 返回 `target_path`，失败时为空；
- SQLite 持久化：任务记录、目标路径、重启恢复、重启后未结束任务标记中断失败、历史保留与裁剪、数据库不可用降级；
- 历史接口：`/api/queue/clear` 移入历史、`/api/history` 查询、`/api/history/clear` 清空。

测试通过 `tests/conftest.py` 把 `TRIM_*` 环境变量指向临时目录，结束后自动清理。
