"""pytest 全局夹具：把应用数据目录隔离到临时目录，连真实 NAS/用户目录都不碰。"""
import os
import shutil
import tempfile

_TEST_ROOT = tempfile.mkdtemp(prefix='musicdl-test-home-')
os.environ['TRIM_PKGETC'] = os.path.join(_TEST_ROOT, 'etc')
os.environ['TRIM_PKGVAR'] = os.path.join(_TEST_ROOT, 'var')
os.environ['TRIM_PKGTMP'] = os.path.join(_TEST_ROOT, 'tmp')
os.environ['TRIM_APPDEST'] = os.path.join(_TEST_ROOT, 'dest')
os.environ.pop('TRIM_DATA_SHARE_PATHS', None)
os.environ['HOME'] = os.path.join(_TEST_ROOT, 'home')
os.makedirs(os.environ['HOME'], exist_ok=True)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)
    try:
        from tests import helpers
        for path in helpers.TEMP_DIRS:
            shutil.rmtree(path, ignore_errors=True)
    except Exception:      # noqa: BLE001
        pass
