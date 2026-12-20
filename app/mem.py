"""内存回收辅助：释放引用后尽量把空闲内存还给系统。"""
import gc


def release_memory():
    gc.collect()
    try:
        import ctypes
        try:
            libc = ctypes.CDLL('libc.so.6')
        except OSError:
            libc = ctypes.CDLL(None)
        libc.malloc_trim(0)
    except Exception:      # noqa: BLE001
        pass
