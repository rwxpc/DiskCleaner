# -*- coding: utf-8 -*-
"""DiskCleaner 公共核心模块：磁盘枚举、体积统计、回收站删除、时间过滤。"""
from __future__ import annotations

import ctypes
import os
import shutil
import time
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Callable, Iterable

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
RECYCLE_FLAG = 0x0040 | 0x0004 | 0x0010 | 0x0400  # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
# v1.4.0：被占用文件改走「重启后自动删除」，需管理员权限（本程序已 requireAdministrator）
DELETE_ACCESS = 0x00010000      # 请求 DELETE 权限，用于探测占用
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000  # 允许对目录打开句柄
MOVEFILE_DELAY_UNTIL_REBOOT = 0x00000004  # MoveFileExW 标志：重启时删除
ERROR_SHARING_VIOLATION = 32

# v1.12.11：Win7 的 SHFileOperationW 每次调用都会重建 Shell 命名空间、
# 同步写回收站索引并向 explorer.exe 广播 SHCNE_DELETE；逐文件调用在文件
# 多时呈 O(N^2) 且内存持续升高。改为一次调用删一批，调用数 N -> N/64。
RECYCLE_BATCH = 64          # 每批最多路径数
RECYCLE_BATCH_CHARS = 8192  # 每批 pFrom 总字符上限，兼容 Win7 缓冲区
# v1.12.12：残留文件重试的批大小。绝不下调到 1（逐文件 Shell 调用是
# Win7 上 CPU 99% / 内存持续升高 / 清理完不成的真实根因）。
RECYCLE_RETRY_BATCH = 8
# v1.12.12：清理诊断计数，供 Win7 真机核对批量是否生效（每次调用重置）。
LAST_CLEAN_DIAG = {"files": 0, "batches": 0, "shell_calls": 0, "retries": 0}

DOC_EXTS = {
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf",
    ".wps", ".et", ".dps", ".odt", ".ods", ".odp", ".rtf",
}

SKIP_DIR_NAMES = {
    "$recycle.bin", "system volume information", "$windows.~ws", "$windows.~bt",
    "windows\\winsxs", "node_modules", "__pycache__", ".git", ".svn", ".hg",
    "appdata\\local\\microsoft\\windows\\innofiles", "perflogs",
}


@dataclass
class ScanItem:
    path: str
    name: str
    category: str
    size: int = 0
    file_count: int = 0
    default_checked: bool = False
    note: str = ""
    rel_base: str = ""
    files: list[str] = field(default_factory=list)
    # 可选元数据：risk 显式风险等级（缺省时由界面按名称推断）；
    # no_clean 表示该类"只统计不清理"；no_recycle 表示直接删除不进回收站。
    risk: str = ""
    no_clean: bool = False
    no_recycle: bool = False
    # v1.5.0：磁盘清理逐项标注。risk 为风险等级；consequence / advice 用于
    # 详情面板的完整「删除后果 / 建议」，consequence_short 用于表格列短标注。
    consequence: str = ""
    advice: str = ""
    consequence_short: str = ""
    # v1.6.0：微信/企业微信跨磁盘扫描结果。roots 为找到的全部数据根目录，
    # scan_info 为诊断信息（如跳过的不可访问磁盘），供详情面板与日志展示。
    roots: list[str] = field(default_factory=list)
    scan_info: str = ""


def human_size(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.2f} PB"


def get_fixed_drives() -> list[str]:
    """返回本机固定磁盘盘符列表，如 ['C:\\', 'D:\\']。"""
    drives = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                letter = f"{chr(65 + i)}:\\"
                try:
                    dtype = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(letter))
                    if dtype == 3:  # DRIVE_FIXED
                        drives.append(letter)
                except Exception:
                    drives.append(letter)
    except Exception:
        for i in range(26):
            p = f"{chr(65 + i)}:\\"
            if os.path.isdir(p):
                drives.append(p)
    return drives


def get_accessible_fixed_drives():
    """返回 (可访问的本地固定磁盘, 被跳过的盘符)。

    v1.6.0：多盘环境下部分盘符可能是未解锁的 BitLocker、RAW 分区、
    未就绪的读卡器或断开的映射盘，对它们 os.listdir 会抛
    PermissionError / FileNotFoundError / OSError。这里逐个验证就绪性与
    访问权限，跳过不可访问盘，保证其余磁盘照常扫描。
    """
    accessible, skipped = [], []
    for drive in get_fixed_drives():
        try:
            if not os.path.isdir(drive):
                skipped.append(drive)
                continue
            os.listdir(drive)
        except (OSError, PermissionError):
            skipped.append(drive)
            continue
        accessible.append(drive)
    return accessible, skipped


def is_reparse(path: str) -> bool:
    try:
        st = os.stat(path, follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def should_skip(path: str) -> bool:
    low = path.lower().replace("/", "\\")
    for name in SKIP_DIR_NAMES:
        if ("\\" + name + "\\") in low or low.endswith("\\" + name):
            return True
    return False


def _scan_entries(path: str, cancel: Callable[[], bool] | None = None,
                  max_depth: int = 24,
                  skip_dir_names: set | None = None) -> Iterable[tuple]:
    """内部遍历：产出 (文件路径, stat_result)，供 iter_files / path_stats 复用。

    v1.12.6：用 os.scandir 的 DirEntry 一次取得文件属性与大小。Windows 上
    DirEntry.stat() 复用目录枚举时的 WIN32_FIND_DATA，无需额外系统调用；旧实现
    os.walk + is_reparse(逐路径 os.stat) + 调用方 getsize 会对每个文件做 2~3
    次 stat，cProfile 实测 nt.stat 占扫描耗时约 80%。
    遍历顺序、dirs 剪枝、重解析点判定、深度公式与 cancel 检查点均与旧版等价。
    v1.12.8：skip_dir_names 非空时按目录名（小写）剪枝，供非 C 盘垃圾文件扫描
    沿用自己独立的 JUNK_SCAN_SKIP_DIRS 规则；默认 None 时行为逐字不变。
    """
    if os.path.isfile(path):
        # 旧 iter_files 对单文件直接 yield（不检查重解析点）；stat 失败给 None，
        # 由调用方按各自旧语义处理（iter_files 仍 yield 路径、path_stats 跳过）。
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            st = None
        yield path, st
        return

    base_depth = path.rstrip("\\/").count("\\")
    cancelled = False

    def _walk(cur):
        nonlocal cancelled
        if cancelled:
            return
        if cancel and cancel():
            cancelled = True
            return
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            return  # 与 os.walk 的 onerror=None 一致：不可访问目录静默跳过
        rel = cur.count("\\") - base_depth
        subdirs, files = [], []
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue  # 与 is_reparse 失败返回 True（跳过）一致
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                continue  # 重解析点目录不递归、重解析点文件不产出
            if e.is_dir(follow_symlinks=False):
                p = e.path
                if skip_dir_names is None:
                    skip = should_skip(p)
                else:
                    skip = e.name.lower() in skip_dir_names
                if not skip and rel < max_depth:
                    subdirs.append(p)
            else:
                files.append((e.path, st))
        for fp, st in files:
            yield fp, st
        for d in subdirs:
            if cancelled:
                return
            for item in _walk(d):
                yield item

    for item in _walk(path):
        yield item


def iter_files(path: str, cancel: Callable[[], bool] | None = None,
               max_depth: int = 24) -> Iterable[str]:
    """安全遍历目录下的文件（跳过重解析点与系统目录，避免死循环）。"""
    for fp, _st in _scan_entries(path, cancel, max_depth):
        yield fp


def path_stats(path: str, cancel: Callable[[], bool] | None = None) -> tuple[int, int]:
    """统计路径下文件总字节数与文件数。"""
    total = count = 0
    for _fp, st in _scan_entries(path, cancel):
        if st is None:
            continue  # 与旧 getsize 抛 OSError 时跳过一致
        total += st.st_size
        count += 1
    return total, count


def iter_file_stats(path: str, cancel: Callable[[], bool] | None = None,
                    max_depth: int = 24,
                    skip_dir_names: set | None = None) -> Iterable[tuple]:
    """遍历并产出 (文件路径, stat_result)，供需要文件大小的扫描模块复用。

    v1.12.7：与 iter_files 完全同源（同一 _scan_entries），仅把遍历时已由
    DirEntry.stat() 取得的 stat_result 一并返回，调用方无需再对同一路径调用
    getsize（省一次 stat 系统调用）。遍历顺序、剪枝、重解析点、深度公式与
    cancel 检查点逐条一致。stat 为 None 表示单文件且 stat 失败，调用方应跳过。
    v1.12.8：skip_dir_names 透传到 _scan_entries，默认 None 时行为逐字不变。
    """
    return _scan_entries(path, cancel, max_depth, skip_dir_names)


def cutoff_timestamp(days: int | None) -> float:
    if not days:
        return 0.0
    return time.time() - days * 86400


def file_within_age(path: str, cutoff: float, st=None) -> bool:
    """判断单个文件是否落在「清理范围」内（最后修改时间早于截止时间）。

    v1.10.1：三个专清「扫描阶段即筛选」与清理层共用同一判定，保证表格里
    显示的文件与实际送回收站的文件口径完全一致。时间基准统一取
    os.path.getmtime —— 即资源管理器里的「修改日期」，对下载 / 接收 /
    生成的缓存文件来说就是它的产生时间；不用 getctime 是因为文件被复制或
    移动后创建时间会被重置，反而会把旧文件误判为新文件。
    cutoff <= 0 表示不限时间；读取时间失败时保守判定为「不在范围内」，
    避免误删无法确认年龄的文件。
    v1.12.8：调用方若已持有遍历时 DirEntry.stat() 得到的 stat_result，可传入
    st 直接读 st_mtime，省掉一次 getmtime 的 stat 系统调用；不传 st 时行为
    与旧版逐字一致（清理层判定等仍走 os.path.getmtime）。
    """
    if not cutoff:
        return True
    if st is not None:
        try:
            return st.st_mtime < cutoff
        except (AttributeError, OSError):
            return False
    try:
        return os.path.getmtime(path) < cutoff
    except OSError:
        return False


def file_stats_older_than(path: str, days: int | None,
                          cancel: Callable[[], bool] | None = None) -> list[tuple]:
    """返回早于指定天数的 (文件路径, stat_result) 列表。

    v1.12.8：与 files_older_than 同一套遍历与「清理范围」时间判定，但把
    DirEntry.stat() 已取得的 stat_result 一并返回，供 WPS 等需要同时统计
    文件大小的调用方复用，避免对每个文件再调一次 getsize。
    """
    cutoff = cutoff_timestamp(days)
    return [(fp, st) for fp, st in iter_file_stats(path, cancel)
            if file_within_age(fp, cutoff, st)]


def files_older_than(path: str, days: int | None,
                     cancel: Callable[[], bool] | None = None) -> list[str]:
    """返回早于指定天数的文件列表（days 为 None 或 0 时返回全部）。

    v1.12.8：改为复用 file_stats_older_than（同一遍历、同一时间判定），
    时间基准改由 st_mtime 取得，省掉每文件一次 getmtime 的 stat；返回类型、
    顺序、口径与旧版逐条一致。
    """
    return [fp for fp, _st in file_stats_older_than(path, days, cancel)]


class SHFILEOPSTRUCTW(ctypes.Structure):
    """模块级单例类型。

    v1.12.11 前 _op_struct() 每删一个文件都动态执行一次 class 定义（ctypes
    元类构造 + 8 个字段描述符），N 个文件 = N 个临时类型对象，在 Win7 大批量
    清理时既吃 CPU 又造成内存抖动。类型只定义一次，每次调用仅创建实例。
    """
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def _op_struct():
    return SHFILEOPSTRUCTW()


def is_file_locked(path: str) -> bool:
    """探测文件/目录是否被其他进程占用（无法以 DELETE 权限独占打开）。

    返回 True 时该文件在当前会话几乎不可能删除（SHFileOperation / os.remove
    都会因 sharing violation 失败），适合改走「重启后删除」。
    """
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        flags = FILE_FLAG_BACKUP_SEMANTICS if os.path.isdir(path) else 0
        handle = k32.CreateFileW(str(path), DELETE_ACCESS, 0, None, 3, flags, None)
        if handle == wintypes.HANDLE(-1).value:
            return k32.GetLastError() == ERROR_SHARING_VIOLATION
        k32.CloseHandle(handle)
        return False
    except Exception:
        return False


def schedule_delete_on_reboot(path: str) -> bool:
    """把路径登记到 Windows「重启时删除」队列，返回是否登记成功。

    调用 MoveFileExW(path, None, MOVEFILE_DELAY_UNTIL_REBOOT)。需管理员权限；
    登记成功意味着下次重启后该文件/目录会被系统自动清除，本次会话仍可见。
    """
    try:
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(os.path.abspath(path))
        return bool(k32.MoveFileExW(buf, None, MOVEFILE_DELAY_UNTIL_REBOOT))
    except Exception:
        return False


def send_to_recycle_bin(paths: Iterable[str], progress=None, cancel=None,
                        reboot_on_locked: bool = False) -> tuple[int, list[str], int]:
    """将文件/目录送入系统回收站，可还原。返回 (成功数, 失败列表, 重启清理数)。

    progress(current, total, path, status) 可选回调，status ∈ {True, False, "reboot"}：
    True=已入回收站；"reboot"=被占用但已登记重启清理；False=确实失败。
    cancel() 返回 True 时提前停止，未处理项不计入失败。

    reboot_on_locked=True 时，删除失败且确认被占用的项会改走 Windows「重启后删除」
    队列（管理员权限下登记到 PendingFileRenameOperations），避免把被系统进程独占
    的临时文件误报为清理失败；登记成功计为第三种成功状态。

    关键点：Shell32.SHFileOperationW 的 pFrom 是「双 NUL 结尾」的宽字符串，
    Python 3 的 c_wchar_p 字段赋值会拒绝内嵌 NUL（ValueError: embedded null
    character）。必须改用 create_unicode_buffer 保留内嵌 NUL，再以 buffer 的地址
    赋给 c_void_p 型 pFrom，否则整个清理流程会静默失败。

    v1.12.11：改为批量调用，消除逐文件 Shell 的 O(N^2)。
    v1.12.12：修正批量实现的致命缺陷 —— 旧版用 _call 的「整批返回值」决定
    是否递归对半拆批，并把 max_batch 单调下调。Win7 上多路径 pFrom +
    FOF_ALLOWUNDO 常返回非 0（或 fAnyOperationsAborted 置位）但文件其实已删除，
    于是 64 个文件被拆出 127 次调用、批大小最终降到 1，彻底退化成逐文件 Shell
    （实测 200 文件：ret=0 时 4 次调用，ret!=0 时 263 次）。这正是 Win7 上
    CPU 99% / 内存持续升高 / 清理一直完不成的真实根因。
    现在固定「一次批量调用 -> exists 判定 -> 仅对残留项按固定小批重试一次」，
    完全不看 Shell 返回值，调用数与 Win7 / Win10 的返回值差异无关。
    """
    LAST_CLEAN_DIAG.update(files=0, batches=0, shell_calls=0, retries=0)
    # v1.12.12：deque 流式消费，处理完一批就少一批，内存随清理进度下降，
    # 不再额外持有一份与 app 层等长的全量 valid 列表直到函数返回。
    pending = deque()
    for p in paths:
        try:
            ap = os.path.abspath(p)
            if os.path.exists(ap):
                pending.append(ap)
        except OSError:
            pass
    total = len(pending)
    LAST_CLEAN_DIAG["files"] = total
    if not pending:
        return 0, [], 0
    ok_count, failed, reboot_count = 0, [], 0

    def _call(buf_text):
        """一次 SHFileOperationW 调用。返回值仅作参考，绝不用于判定成败。"""
        LAST_CLEAN_DIAG["shell_calls"] += 1
        buf = ctypes.create_unicode_buffer(buf_text)
        op = _op_struct()
        op.hwnd = None
        op.wFunc = 3  # FO_DELETE
        op.pFrom = ctypes.cast(buf, ctypes.c_wchar_p)
        op.pTo = None
        op.fFlags = RECYCLE_FLAG
        try:
            ret = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        except Exception:
            return False
        return ret == 0 and not op.fAnyOperationsAborted

    def _fail_or_reboot(p):
        nonlocal reboot_count
        if reboot_on_locked and is_file_locked(p) and schedule_delete_on_reboot(p):
            reboot_count += 1
            return "reboot"
        failed.append(p)
        return False

    def _is_gone(p):
        try:
            return not os.path.exists(p)
        except OSError:
            return False

    def _delete_batch(batch):
        """删一批并返回每个路径是否已消失：固定 1 次批量调用 + 残留小批重试。

        不递归、不对半拆、不下调批大小：Win7 的整批返回值不可靠，只能以
        os.path.exists 逐项判定。任何返回值下调用数都恒为 ceil(N/64)。
        """
        _call("\0".join(batch) + "\0\0")
        gone = [_is_gone(p) for p in batch]
        still = [p for p, ok in zip(batch, gone) if not ok]
        if still:
            LAST_CLEAN_DIAG["retries"] += 1
            # 仅对残留项按固定小批重试一次；即便 Win7 拒绝多路径 pFrom，
            # 也保持 8 个一批，绝不退化成逐文件调用。
            for k in range(0, len(still), RECYCLE_RETRY_BATCH):
                chunk = still[k:k + RECYCLE_RETRY_BATCH]
                _call("\0".join(chunk) + "\0\0")
            for i, p in enumerate(batch):
                if not gone[i]:
                    gone[i] = _is_gone(p)
        return gone

    processed = 0
    while pending:
        # 批边界检查 cancel：点「停止清理」后最多再删当前一批（<=64 项），
        # 不会再启动新的 Shell 调用。
        if cancel and cancel():
            break
        # 按数量 + 总字符数双重限制组批，Win7 上避免超长 pFrom 缓冲区
        batch, chars = [], 0
        while pending:
            p = pending[0]
            need = len(p) + 1
            if batch and (len(batch) >= RECYCLE_BATCH
                          or chars + need > RECYCLE_BATCH_CHARS):
                break
            pending.popleft()
            batch.append(p)
            chars += need
        if not batch:
            break
        start = processed + 1  # 本批在 valid 中的 1-based 起始序号
        LAST_CLEAN_DIAG["batches"] += 1
        # pFrom = "路径\0路径\0…\0\0"，一次 Shell 调用删整批
        gone_flags = _delete_batch(batch)
        for j, (p, gone) in enumerate(zip(batch, gone_flags), start):
            if gone:
                # 批量调用不逐项返回状态：文件已消失即成功；部分失败会留下文件
                ok_count += 1
                st = True
            else:
                st = _fail_or_reboot(p)
            if progress:
                try:
                    progress(j, total, p, st)
                except Exception:
                    pass
        processed += len(batch)
        # 每批主动让出 CPU：sleep(0) 只让出剩余时间片，不真正降占用；
        # 2ms 的休眠让系统在长清理中始终拿得到时间片。
        time.sleep(0.002)
    return ok_count, failed, reboot_count


def delete_permanent(paths: Iterable[str], progress=None, cancel=None,
                     reboot_on_locked: bool = False) -> tuple[int, list[str], int]:
    """永久删除（不进回收站），用于回收站等已在回收站中的文件。

    返回 (成功数, 失败列表, 重启清理数)；progress 状态语义同 send_to_recycle_bin。
    """
    import shutil
    ok_count, failed, reboot_count = 0, [], 0
    valid = []
    for p in paths:
        try:
            ap = os.path.abspath(p)
            if os.path.exists(ap):
                valid.append(ap)
        except OSError:
            pass
    total = len(valid)
    for idx, p in enumerate(valid, 1):
        if cancel and cancel():
            break
        # v1.12.10：每 32 个文件主动让出一次 CPU，大批量删除不独占核心
        if idx % 32 == 0:
            time.sleep(0)
        done = False
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
                done = True
            elif os.path.isfile(p) or os.path.islink(p):
                os.remove(p)
                done = True
        except OSError:
            done = False
        status = True if done else False
        if done:
            ok_count += 1
        elif reboot_on_locked and is_file_locked(p) and schedule_delete_on_reboot(p):
            reboot_count += 1
            status = "reboot"
        else:
            failed.append(p)
        if progress:
            try:
                progress(idx, total, p, status)
            except Exception:
                pass
    return ok_count, failed, reboot_count


def unique_dest(src: str, dest_root: str, rel_base: str = "") -> str:
    """生成不冲突的目标路径，保持原目录结构。"""
    base = rel_base or os.path.dirname(src)
    try:
        rel = os.path.relpath(src, base)
    except ValueError:
        rel = os.path.basename(src)
    if rel.startswith(".."):
        rel = os.path.basename(src)
    target = os.path.join(dest_root, rel)
    name, ext = os.path.splitext(target)
    i = 1
    while os.path.exists(target):
        target = f"{name}_{i}{ext}"
        i += 1
    return target


def move_preserving_tree(files: Iterable[str], dest_root: str,
                         rel_base: str = "") -> tuple[int, list[str]]:
    """按原目录结构移动文件到指定文件夹，返回 (成功数, 失败列表)。"""
    os.makedirs(dest_root, exist_ok=True)
    moved, failed = 0, []
    for src in files:
        try:
            target = unique_dest(src, dest_root, rel_base)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.move(src, target)
            moved += 1
        except Exception:
            failed.append(src)
    return moved, failed


def is_document(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in DOC_EXTS


def scan_directory_names(roots: Iterable[str], names: set[str],
                         cancel: Callable[[], bool] | None = None,
                         max_depth: int = 8) -> list[str]:
    """在给定根目录（磁盘）下按目录名查找，返回匹配目录的完整路径。

    v1.6.0：
      * 命中目录加入结果后不再深入其内部，避免遍历庞大的微信数据目录；
      * 无权限 / 不可访问目录静默跳过，不中断本盘扫描；
      * 每个根目录独立 try/except，单盘失败不影响其余磁盘。
    v1.12.9：改用 os.scandir + DirEntry.stat(follow_symlinks=False) 复用目录
    枚举时已取得的属性做重解析点判定，消除旧 os.walk + 逐目录 is_reparse 的
    os.stat（真机 WPS 扫描 98% 的 stat 来自这里）。遍历顺序、命中判定、
    max_depth 公式、should_skip 剪枝、cancel 检查点与旧版逐条等价。
    """
    found: list[str] = []
    seen: set[str] = set()
    low_names = {n.lower() for n in names}

    def _walk(cur: str, base_depth: int) -> bool:
        if cancel and cancel():
            return True
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except (OSError, PermissionError):
            return False
        depth = cur.count("\\") - base_depth
        kept = []
        for e in entries:
            try:
                entry_is_dir = e.is_dir()
            except (OSError, PermissionError):
                continue
            if not entry_is_dir:
                continue
            full = e.path
            if e.name.lower() in low_names:
                low = os.path.normcase(os.path.abspath(full))
                if low not in seen:
                    seen.add(low)
                    found.append(full)
                continue  # 命中后不再深入
            if depth >= max_depth:
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except (OSError, PermissionError):
                continue
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            if should_skip(full):
                continue
            kept.append(full)
        # 与 os.walk 一致：先处理完整层目录名（found），再递归保留子目录
        for full in kept:
            if _walk(full, base_depth):
                return True
        return False

    for root in roots:
        try:
            if not os.path.isdir(root):
                continue
        except (OSError, PermissionError):
            continue
        if _walk(root, root.rstrip("\\/").count("\\")):
            return found
    return found
