# -*- coding: utf-8 -*-
"""WPS 缓存专清模块。"""
from __future__ import annotations
import os
from core import (
    ScanItem, get_fixed_drives, path_stats, scan_directory_names,
    should_skip, file_stats_older_than, FILE_ATTRIBUTE_REPARSE_POINT,
)

KINGSOFT_NAMES = {"kingsoft", "wps office"}
CLOUD_NAMES = {"wps cloud files"}
BACKUP_NAMES = {"backup"}
CACHE_DIR_NAMES = {"cache", "caches", "temp", "tmp", "log", "logs", "crash"}
LABELS = {
    "backup": "本地自动备份 (office6\\backup)",
    "cloud": "云同步缓存 (WPS Cloud Files)",
    "cache": "缓存", "caches": "缓存", "temp": "临时文件", "tmp": "临时文件",
    "log": "日志", "logs": "日志", "crash": "崩溃报告",
}


def _dedup(paths):
    seen, out = set(), []
    for p in paths:
        k = p.lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def find_wps_roots(cancel) -> tuple[list[str], list[str]]:
    """返回 (Kingsoft 目录列表, WPS Cloud Files 目录列表)。"""
    user = os.environ.get("USERPROFILE", "")
    appdata = os.environ.get("APPDATA", os.path.join(user, "AppData", "Roaming"))
    local = os.environ.get("LOCALAPPDATA", os.path.join(user, "AppData", "Local"))
    k_roots: list[str] = []
    for base in (appdata, local, os.path.join(user, "Documents"), user):
        p = os.path.join(base, "Kingsoft")
        if os.path.isdir(p):
            k_roots.append(p)
    for p in scan_directory_names(get_fixed_drives(), KINGSOFT_NAMES, cancel, max_depth=5):
        k_roots.append(p)
    c_roots = list(scan_directory_names(get_fixed_drives(), CLOUD_NAMES, cancel, max_depth=6))
    return _dedup(k_roots), _dedup(c_roots)


def scan_wps(cancel, progress=None, days=0) -> list[ScanItem]:
    """枚举 WPS 缓存目录；v1.10.1 起 days>0 时只统计「清理范围」内的文件。

    按时间筛选时每个目录的 size / file_count 只累加早于截止时间的旧文件，
    并把这些文件的精确路径写入 ScanItem.files —— 表格显示多少、清理就删
    多少，且不会因整目录删除而误删范围内较新的文件。days == 0 时保持
    原来的整目录统计与清理方式不变。
    """
    k_roots, c_roots = find_wps_roots(cancel)
    items: list[ScanItem] = []
    seen: set[str] = set()

    def add(path, kind, root):
        key = path.lower()
        if key in seen or not os.path.isdir(path) or cancel():
            return
        if days:
            matched = file_stats_older_than(path, days, cancel)
            size = 0
            for _fp, st in matched:
                if st is not None:
                    size += st.st_size  # 旧 os.path.getsize 抛 OSError 时 pass
            count = len(matched)
            files = [fp for fp, _st in matched]
        else:
            size, count = path_stats(path, cancel)
            files = []
        if size <= 0 and count == 0:
            return
        seen.add(key)
        rel = os.path.relpath(path, root) if root else path
        items.append(ScanItem(
            path=path,
            name=f"WPS · {rel}",
            category=LABELS.get(kind, kind),
            size=size,
            file_count=count,
            default_checked=True,
            note=path,
            rel_base=root or os.path.dirname(path),
            files=files,
        ))
        if progress:
            progress(f"扫描 WPS: {rel}")

    def _walk_wps(root, on_layer, prune_skip):
        """按 os.walk(topdown=True, followlinks=False) 的语义遍历 root 下目录树，
        但用 os.scandir + DirEntry.stat(follow_symlinks=False) 复用目录枚举时的
        属性做重解析点剪枝，消除逐目录 is_reparse 的 os.stat（v1.12.9）。
        对每层调用 on_layer(cur, kept)，kept 为保留子目录的 [(name, full)]，
        顺序与 os.walk 的 dirs 一致；命中名字的目录仍会继续深入（与原版一致）。
        返回 True 表示因 cancel 中止。"""
        def _walk(cur):
            if cancel():
                return True
            try:
                with os.scandir(cur) as it:
                    entries = list(it)
            except (OSError, PermissionError):
                return False
            kept = []
            for e in entries:
                try:
                    if not e.is_dir():
                        continue
                except (OSError, PermissionError):
                    continue
                full = e.path
                try:
                    st = e.stat(follow_symlinks=False)
                except (OSError, PermissionError):
                    continue
                if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if prune_skip and should_skip(full):
                    continue
                kept.append((e.name, full))
            on_layer(cur, kept)
            for _name, full in kept:
                if _walk(full):
                    return True
            return False
        return _walk(root)

    for root in k_roots:
        if cancel():
            break

        def _hit(cur, kept, _root=root):
            for name, full in kept:
                low = name.lower()
                if low in BACKUP_NAMES:
                    add(full, "backup", _root)
                elif low in CACHE_DIR_NAMES:
                    add(full, low, _root)

        if _walk_wps(root, _hit, True):
            break

    for root in c_roots:
        if cancel():
            break
        add(root, "cloud", os.path.dirname(root))

        def _hit_cloud(cur, kept, _root=root):
            for name, full in kept:
                if name.lower() in CACHE_DIR_NAMES:
                    add(full, name.lower(), _root)

        if _walk_wps(root, _hit_cloud, False):
            break

    items.sort(key=lambda x: x.size, reverse=True)
    return items
