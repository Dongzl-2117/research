"""备份目录和原图在同一块 APFS 盘上时，新图片、新附件用克隆放进备份：两边各有一个文件，删一边、改一边都不影响另一边，
只是不再各占一份地方。换了别的盘（外接盘、网盘）克隆不了，什么都不做，留给后面的 rsync 照常复制。

    python3 scripts/clone_media.py 原图目录 备份目录
"""

import ctypes
import errno
import os
import sys

# 不在同一块盘、文件系统不支持克隆：不算错，交给 rsync。
UNSUPPORTED = {errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


def clonefile(source, target):
    """macOS 的 clonefile(2)：时间、权限一起带过去。别的系统没有这个调用。"""
    call = getattr(ctypes.CDLL(None, use_errno=True), "clonefile", None)
    if call is None:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))
    if call(os.fsencode(source), os.fsencode(target), 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


def clone_missing(source, target, clone=clonefile):
    """只补备份里还没有的文件，已有的一个不碰。返回补了几个；这块盘克隆不了时返回 None。"""
    done = 0
    for folder, _, names in os.walk(source):
        inside = os.path.join(target, os.path.relpath(folder, source))
        for name in names:
            origin, copy = os.path.join(folder, name), os.path.normpath(os.path.join(inside, name))
            if os.path.islink(origin) or os.path.lexists(copy):
                continue
            os.makedirs(inside, exist_ok=True)
            try:
                clone(origin, copy)
            except OSError as exc:
                if exc.errno in UNSUPPORTED:
                    return None
                raise
            done += 1
    return done


if __name__ == "__main__":
    count = clone_missing(sys.argv[1], sys.argv[2])
    print("这块盘不能克隆，照常复制" if count is None else f"克隆了 {count} 个新文件，不另占地方")
