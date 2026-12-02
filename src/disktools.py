# -*- coding: utf-8 -*-
"""「磁盘清理」与「扫描大文件」的扫描实现。

「磁盘清理」默认扫描 C 盘时逐项列出 14 类可清理项（系统目录与当前用户目录），
每一项自带风险等级、删除后果、建议与表格短标注，界面可逐行标注展示。
个别只统计项（no_clean）只统计占用、不参与清理；高风险项默认不勾选，由用户自行判断。
v1.11.0 起支持「扫描范围」：选择非 C 盘时不套用上述 C 盘专有路径，改为
只按垃圾文件规则扫描该盘上的临时文件 / 缓存 / 日志 / 备份 / 转储等垃圾文件。
"""
from __future__ import annotations
import glob
import os
from core import ScanItem, iter_files, iter_file_stats, path_stats, is_reparse


def _home() -> str:
    return os.environ.get("USERPROFILE", os.path.expanduser("~"))


def _local() -> str:
    return os.environ.get("LOCALAPPDATA", os.path.join(_home(), "AppData", "Local"))


def _windir() -> str:
    return os.environ.get("WINDIR", r"C:\Windows")


def _programdata() -> str:
    return os.environ.get("PROGRAMDATA", r"C:\ProgramData")


def _system32() -> str:
    return os.path.join(_windir(), "System32")


def _chrome_roots():
    """常见 Chromium 内核浏览器的 User Data 目录（Chrome / Edge / 360 等）。"""
    return [
        os.path.join(_local(), "Google", "Chrome", "User Data"),
        os.path.join(_local(), "Microsoft", "Edge", "User Data"),
    ]


def _browser_paths():
    out = []
    for root in _chrome_roots():
        for profile in ("Default", "*"):
            for cache in ("Cache", "Code Cache", "GPUCache"):
                out.append(os.path.join(root, profile, cache))
    # IE / 旧版 Edge 的临时网文件
    out.append(os.path.join(_local(), "Microsoft", "Windows", "INetCache", "*"))
    return out


def _install_residue_paths():
    """软件安装 / 更新残留：各类应用下载、装完就不再使用的安装包与更新缓存。

    扫描范围参考 DiskMate「更新器残留安装包」(key=updaters) 的设置：
      * 扫描根是当前用户的 %LOCALAPPDATA%（不是 C:\\Windows 或 ProgramData）；
      * 枚举其一级子目录，目录名包含 update / updater 即收录；
      * 追加 Ollama\\updates、electron\\Cache 两个应用更新缓存目录。
    在此基础上补充几个同类的「应用更新器下载缓存」（Chrome / Edge 更新器、
    SquirrelTemp），它们同样只是下载下来的安装包，装完即可删。

    **不再扫描** Windows Installer 补丁缓存 ($PatchCache$)、ProgramData\\Package
    Cache、Downloaded Program Files、ClickOnce、ClickToRun 等系统级安装缓存：
    这些是修复 / 卸载 / 回退软件时可能要用到的原始安装包，删除有副作用，
    不属于「装完就没用」的残留，故从本类别中移除。
    """
    local = _local()
    found: list[str] = []
    # ① DiskMate 主干：LocalAppData 一级目录中名字含 update 的更新器目录
    try:
        for name in os.listdir(local):
            if "update" not in name.lower():
                continue
            p = os.path.join(local, name)
            if os.path.isdir(p) and not os.path.islink(p):
                found.append(p)
    except OSError:
        pass
    # ② DiskMate 固定的两个应用更新缓存
    found.append(os.path.join(local, "Ollama", "updates"))
    found.append(os.path.join(local, "electron", "Cache"))
    # ③ 同类补充：常见更新器的下载缓存（同为「已下载的安装包」）
    found.extend([
        os.path.join(local, "Google", "Update", "Download"),
        os.path.join(local, "Microsoft", "EdgeUpdate", "Download"),
        os.path.join(local, "SquirrelTemp"),
    ])
    # 去重、只保留确实存在的目录
    seen, out = set(), []
    for p in found:
        if not p or not os.path.isdir(p):
            continue
        key = os.path.normcase(os.path.abspath(p))
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _roaming() -> str:
    return os.environ.get("APPDATA", os.path.join(_home(), "AppData", "Roaming"))


def _dev_cache_paths():
    """开发语言 / 包管理器下载的依赖包缓存。

    扫描范围参考 DiskMate「清理体检」的 step.pkg 与「Python / .NET / Java 缓存」
    两个步骤（key = npm / yarn / pnpm / pip / nuget / gradle / npminstall）：
    这些只是包管理器下载下来的依赖包与压缩包缓存，删除后下次安装依赖会重新
    下载，不影响已经装好的项目、程序与任何个人数据。
    """
    local, roaming, home = _local(), _roaming(), _home()
    return [
        os.path.join(roaming, "npm-cache"),
        os.path.join(local, "npm-cache"),
        os.path.join(local, "Yarn", "Cache"),
        os.path.join(local, "pnpm-store"),
        os.path.join(local, "pnpm", "store"),
        os.path.join(local, "pip", "Cache"),
        os.path.join(home, ".nuget", "packages"),
        os.path.join(home, ".gradle", "caches"),
        os.path.join(home, ".npminstall_tarball"),
    ]


# C 盘 14 类可清理项。paths 支持 * 通配（缩略图/图标缓存是 .db 文件，不是目录）；
# content_only=True 表示只清目录内容、保留目录本身，避免破坏系统/程序依赖的关键目录；
# no_clean=True 表示只统计占用、绝不参与清理。
JUNK_CATEGORIES = [
    dict(
        name="临时文件和日志文件",
        paths=lambda: [
            os.path.join(_windir(), "Logs"),
            os.path.join(_windir(), "System32", "LogFiles"),
            os.path.join(_windir(), "debug"),
            os.path.join(_windir(), "Panther"),
        ],
        risk="低风险", checked=True,
        note="系统运行日志、安装日志（C:\\Windows\\Logs、System32\\LogFiles 等）",
        consequence="仅删除历史日志与安装记录，不影响系统运行和已安装的软件；"
                    "日后排查系统故障时会缺少历史记录。",
        advice="可放心清理；若正在排查系统问题，建议先保留日志。",
        short="仅删历史日志，无系统影响",
        content_only=True,
    ),
    dict(
        name="软件安装或更新残留文件",
        paths=_install_residue_paths,
        risk="低风险", checked=True,
        note="各类应用下载、装完就不再使用的安装包与更新缓存（%LOCALAPPDATA% 下名称含 "
             "update / updater 的更新器目录，以及 Ollama\\updates、electron\\Cache、"
             "Chrome / Edge / Squirrel 更新下载目录等）",
        consequence="只清理应用下载完成的安装包与更新缓存，已安装的软件、系统补丁与个人文件"
                    "均不受影响；日后应用需要更新时会自行重新下载。不触碰 Windows Installer "
                    "补丁缓存与程序安装包缓存，因此不影响软件的修复 / 卸载 / 回退。",
        advice="低风险，可放心清理，建议每次都勾上；若某个应用正在下载更新，"
               "被占用文件会被跳过或安排重启后清理。",
        short="删已下载安装包，可重新下载",
        content_only=True,
        show_roots=True,
    ),
    dict(
        name="开发语言包缓存",
        paths=_dev_cache_paths,
        risk="低风险", checked=True,
        note="npm / Yarn / pnpm / pip / NuGet / Gradle 等包管理器下载的依赖包缓存"
             "（npm-cache、Yarn\\Cache、pnpm-store、pip\\Cache、.nuget\\packages、"
             ".gradle\\caches、.npminstall_tarball 等）",
        consequence="只删除包管理器下载缓存，已安装好的项目、依赖与程序功能均不受影响；"
                    "下次安装依赖时会重新下载，耗时变长，网络不好时尤其明显。",
        advice="低风险，可放心删，建议每次都勾上；若网络较慢或正在离线开发，可先保留。",
        short="删包缓存，依赖会重新下载",
        content_only=True,
        show_roots=True,
    ),
    dict(
        name="字体缓存",
        paths=lambda: [
            os.path.join(_local(), "FontCache"),
            os.path.join(_windir(), "ServiceProfiles", "LocalService",
                         "AppData", "Local", "FontCache"),
        ],
        risk="低风险", checked=True,
        note="系统与应用的字体渲染缓存（FontCache 目录）",
        consequence="只删除字体缓存数据，系统会按需重新生成，个别软件首次显示字体"
                    "可能稍慢；不会删除任何已安装的字体文件。",
        advice="可放心清理；空间收益通常不大。被系统占用的缓存文件会被跳过"
               "或安排重启后清理。",
        short="字体缓存按需重建",
        content_only=True,
    ),
    dict(
        name="预读取文件(Prefetch)",
        paths=lambda: [
            os.path.join(_windir(), "Prefetch"),
        ],
        risk="中风险", checked=False,
        note="Windows 预读取加速数据（C:\\Windows\\Prefetch）",
        consequence="删除后程序与开机首次启动会略慢，Windows 会在后续使用中自动重建"
                    "预读数据；不影响任何个人文件。",
        advice="不必频繁清理，系统会自动重建；空间紧张时再勾选。",
        short="首次启动略慢，自动重建",
        content_only=True,
    ),
    dict(
        name="缩略图缓存",
        paths=lambda: [
            os.path.join(_local(), "Microsoft", "Windows", "Explorer", "thumbcache_*.db"),
            os.path.join(_local(), "Microsoft", "Windows", "Explorer", "ThumbCache", "*"),
        ],
        risk="低风险", checked=True,
        note="资源管理器缩略图缓存数据库（thumbcache_*.db）",
        consequence="只清空缩略图缓存，首次打开含图片的文件夹时会重新生成预览、略慢；"
                    "不会删除或改动任何原始图片。",
        advice="可放心清理，系统会自动重建。",
        short="缩略图重建，原图不动",
        content_only=False,
    ),
    dict(
        name="图标缓存",
        paths=lambda: [
            os.path.join(_local(), "IconCache.db"),
            os.path.join(_local(), "Microsoft", "Windows", "Explorer", "iconcache_*.db"),
        ],
        risk="中风险", checked=False,
        note="桌面与资源管理器图标缓存（IconCache.db / iconcache_*.db）",
        consequence="桌面与资源管理器图标可能短暂显示为空白或旧图标，重启资源管理器"
                    "或重启电脑后自动重建；不影响程序功能与数据。",
        advice="仅在图标显示异常时清理；必要时重启资源管理器。",
        short="图标短暂异常，自动重建",
        content_only=False,
    ),
    dict(
        name="系统临时文件",
        paths=lambda: [
            os.path.join(_windir(), "Temp"),
        ],
        risk="低风险", checked=True,
        note="系统临时目录 C:\\Windows\\Temp 中的内容（保留目录本身）",
        consequence="只删除临时文件，程序下次运行时按需重建，不涉及个人数据；"
                    "被占用的文件会安排重启后清理。",
        advice="放心删，建议每次都勾上。",
        short="临时文件自动重建",
        content_only=True,
    ),
    dict(
        name="Windows 更新缓存",
        paths=lambda: [
            os.path.join(_windir(), "SoftwareDistribution", "Download"),
        ],
        risk="低风险", checked=True,
        note="Windows 更新下载缓存 C:\\Windows\\SoftwareDistribution\\Download（C 盘占用大头）",
        consequence="只删除已下载的更新包与分片，不影响已安装的补丁与系统运行；"
                    "若此刻正在下载更新会中断本次下载，重新检查更新即可自动补齐。",
        advice="可放心清理，通常能释放数 GB；清理后首次检查更新会重新下载。",
        short="更新包会自动重新下载",
        content_only=True,
    ),
    dict(
        name="Windows.old 残留目录",
        paths=lambda: [
            os.path.join(os.path.splitdrive(_windir())[0] + os.sep, "Windows.old"),
        ],
        risk="高风险", checked=False,
        note="升级大版本后遗留的旧系统与旧版本组件（C:\\Windows.old，常达 10–30 GB）",
        consequence="删除后无法回退到升级前的 Windows 版本，也无法再用旧系统文件修复；"
                    "虽送入回收站可还原，但目录极大、占用回收站空间且还原耗时。"
                    "刚升级完请确认新系统稳定后再处理。",
        advice="高风险：请确认新系统已稳定运行再清理。更推荐用系统自带『设置 → 系统 → "
               "存储 → 临时文件』或『磁盘清理 → 以前的 Windows 安装』清理。"
               "组件存储 (WinSxS) 不在本项内，需用 DISM 命令处理，本工具不直接删除。",
        short="删除后无法回退旧系统",
        content_only=False,
    ),
    dict(
        name="DirectX 着色器缓存",
        paths=lambda: [
            os.path.join(_local(), "Microsoft", "DirectX", "Shader Cache"),
            os.path.join(_local(), "D3DSCache"),
            os.path.join(_windir(), "System32", "D3DSCache"),
            os.path.join(_local(), "NVIDIA", "DXCache"),
            os.path.join(_local(), "AMD", "DxCache"),
        ],
        risk="低风险", checked=True,
        note="游戏与图形程序的着色器编译缓存（DirectX Shader Cache）",
        consequence="游戏与图形程序首次运行时需重新编译着色器，可能短暂卡顿；"
                    "不影响存档、设置与程序功能。",
        advice="可清理；大型游戏较多时首次加载会稍久。",
        short="着色器重建，首次略卡",
        content_only=True,
    ),
    dict(
        name="用户临时文件",
        paths=lambda: [
            os.path.join(_local(), "Temp"),
        ],
        risk="低风险", checked=True,
        note="用户临时目录 C:\\Users\\<用户名>\\AppData\\Local\\Temp 中的内容（保留目录本身）",
        consequence="只删除 Temp 文件夹内容并保留目录本身，程序下次运行时自动重建，"
                    "不涉及个人数据；被进程占用项安排重启后清理。",
        advice="放心删，建议每次都勾上。",
        short="临时文件自动重建",
        content_only=True,
    ),
    dict(
        name="浏览器缓存",
        paths=_browser_paths,
        risk="中风险", checked=False,
        note="Chrome / Edge 等浏览器的网页、代码与 GPU 缓存（含 INetCache）",
        consequence="仅清理网页缓存副本，首次打开网页略慢；账号、书签、历史记录、"
                    "扩展、Cookie 与下载文件均不受影响。",
        advice="可清理；不会删除任何个人数据。若依赖离线网页，建议先确认。",
        short="首次开网页略慢",
        content_only=True,
    ),
    dict(
        name="系统错误报告",
        paths=lambda: [
            # DiskMate「崩溃转储」(step.crash)：WER 下的报告队列与存档，以及
            # 用户级 CrashDumps。用 * 展开 WER 一级子目录，避免与 WER 根目录
            # 递归统计重复计数。
            os.path.join(_programdata(), "Microsoft", "Windows", "WER", "ReportQueue"),
            os.path.join(_programdata(), "Microsoft", "Windows", "WER", "ReportArchive"),
            os.path.join(_local(), "Microsoft", "Windows", "WER", "ReportQueue"),
            os.path.join(_local(), "Microsoft", "Windows", "WER", "ReportArchive"),
            os.path.join(_local(), "CrashDumps"),
        ],
        risk="低风险", checked=True,
        note="Windows 错误报告与程序崩溃转储（WER\\ReportQueue、WER\\ReportArchive、"
             "%LOCALAPPDATA%\\CrashDumps 等）",
        consequence="只删除历史崩溃转储与错误报告归档，不影响系统运行、已装软件与"
                    "任何个人数据；日后排查蓝屏或软件崩溃原因时会缺少这些诊断记录。",
        advice="低风险，可放心清理；若正在排查某个软件的崩溃，建议先保留。",
        short="只删崩溃转储，无系统影响",
        content_only=True,
    ),
]


def _expand(patterns) -> list[str]:
    """展开路径候选（支持 * 通配），只保留确实存在的目录或文件，并去重。"""
    out: list[str] = []
    for p in patterns:
        if not p:
            continue
        if any(ch in p for ch in "*?["):
            try:
                out.extend(glob.glob(p))
            except OSError:
                pass
        elif os.path.exists(p):
            out.append(p)
    seen, uniq = set(), []
    for p in out:
        if not os.path.exists(p):
            continue
        key = os.path.normcase(os.path.abspath(p))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(p)
    return uniq


def is_c_drive(drive: str) -> bool:
    """规范化判断盘符是否为 C 盘（get_fixed_drives 返回 'C:\\' 形式）。"""
    return drive.replace("/", "\\").rstrip("\\/").upper() == "C:"


# ---------------------------------------------------------------------------
# v1.11.0「扫描范围」：选择非 C 盘时的垃圾文件扫描规则。
# 14 类清理项全部是 C 盘专有路径（C:\Windows\...、%LOCALAPPDATA%、浏览器缓存
# 等），把它们照搬到 D/E 盘没有意义；因此非 C 盘改为只按文件类型识别散落在
# 该盘上的垃圾文件，逐类汇总、精确到文件、一律送回收站（可恢复）。
# 与 C 盘 14 类共用 ScanItem 结构，表格 / 风险三色 / 详情面板 / 清理链路零改动。
# ---------------------------------------------------------------------------
JUNK_FILE_RULES = [
    dict(
        name="临时文件", exts={".tmp", ".temp", ".~tmp"}, names=set(),
        prefixes=("~$",), risk="低风险", checked=True,
        note="程序运行时产生的临时文件（*.tmp / *.temp / ~$ 开头的 Office 临时文件）",
        consequence="仅删除临时残留文件，不影响任何文档与已安装程序；正在被占用的文件会跳过或安排重启后清理。",
        advice="低风险，可放心清理。",
        short="仅删临时残留，可放心删",
    ),
    dict(
        name="崩溃转储文件", exts={".dmp", ".mdmp"}, names=set(), prefixes=(),
        risk="低风险", checked=True,
        note="程序或系统崩溃时生成的内存转储文件（*.dmp / *.mdmp），常达数百 MB",
        consequence="只删除历史崩溃转储，不影响系统运行；日后排查蓝屏或软件崩溃时会缺少诊断记录。",
        advice="可放心清理；若正在排查崩溃原因，建议先保留。",
        short="只删崩溃转储，无系统影响",
    ),
    dict(
        name="缩略图与图标缓存", exts=set(),
        names={"thumbs.db", "ehthumbs.db", "ehthumbs_vista.db", "iconcache.db"},
        prefixes=(), risk="低风险", checked=True,
        note="资源管理器生成的缩略图 / 图标缓存数据库（Thumbs.db、ehthumbs.db 等）",
        consequence="删除后首次打开含图片的文件夹会重新生成预览，略慢；不会改动或删除任何原始文件。",
        advice="可放心清理，系统会自动重建。",
        short="缩略图重建，原文件不动",
    ),
    dict(
        name="未完成的下载残留", exts={".crdownload", ".part", ".partial", ".download"},
        names=set(), prefixes=(), risk="低风险", checked=True,
        note="浏览器 / 下载工具未下载完成的分片文件（*.crdownload / *.part / *.partial）",
        consequence="只删除未完成的下载分片，不影响已下载完成的文件；若某个下载仍在进行，请不要勾选。",
        advice="低风险；如正在下载大文件，建议等下载完成后再清理。",
        short="仅删未完成下载分片",
    ),
    dict(
        name="备份与旧版本文件", exts={".bak", ".old", ".backup", ".orig"},
        names=set(), prefixes=(), risk="中风险", checked=False,
        note="软件升级或编辑时留下的备份 / 旧版本文件（*.bak / *.old / *.backup）",
        consequence="这类文件可能是可回退的唯一旧版本，删除后需从回收站还原；不影响当前正在使用的文件。",
        advice="中风险：默认不勾选，请逐项确认后再决定。",
        short="可能是唯一备份，需确认",
    ),
    dict(
        name="日志文件", exts={".log"}, names=set(), prefixes=(),
        risk="中风险", checked=False,
        note="程序与系统运行日志（*.log）",
        consequence="删除后排查软件故障时会缺少历史记录；不影响程序当前运行，可从回收站还原。",
        advice="中风险：默认不勾选，正在排查问题时建议保留。",
        short="仅删历史日志，排查需保留",
    ),
]

# 非 C 盘遍历时跳过的目录名（小写）：避免扫进另一套 Windows / 程序安装、
# 回收站 / 系统卷信息，以及版本控制 / 依赖目录。只作用于本扫描函数，
# 不写入 core.iter_files / should_skip，不影响其他模块。
JUNK_SCAN_SKIP_DIRS = {
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws",
    "boot", "efi", "recovery", "perflogs", "msocache", "system32", "syswow64",
    "node_modules", ".git", ".svn", ".hg", "__pycache__",
}


def _junk_rule_for(filename: str):
    """按文件名 / 扩展名匹配垃圾文件规则，未命中返回 None。"""
    low = filename.lower()
    _, ext = os.path.splitext(low)
    for rule in JUNK_FILE_RULES:
        if ext in rule["exts"] or low in rule["names"]:
            return rule
        if any(low.startswith(p) for p in rule["prefixes"]):
            return rule
    return None


def scan_junk_files(drive, cancel, progress=None) -> list[ScanItem]:
    """扫描单个非 C 盘上的垃圾文件，按 JUNK_FILE_RULES 逐类汇总为 ScanItem。

    v1.11.0：只按文件名 / 扩展名模式识别垃圾文件，不套用 C 盘那 14 类系统
    专有路径；遍历时剪枝系统 / 程序 / 回收站目录，跳过重解析点与内核独占
    文件。清理目标一律是精确文件路径（files），绝不整目录删除，与
    「所见即所删」「混合目录防误删」约定一致。
    v1.12.8：遍历改用 core.iter_file_stats()（os.scandir / DirEntry.stat），
    直接读 st.st_size，不再对每个命中文件调 is_reparse + getsize；剪枝规则
    JUNK_SCAN_SKIP_DIRS 经 skip_dir_names 透传，输出（类别 / 大小 / 文件数 /
    精确路径 / roots / 顺序）与 os.walk 版逐条一致。
    """
    buckets = {
        r["name"]: {"rule": r, "size": 0, "count": 0, "files": [], "roots": set()}
        for r in JUNK_FILE_RULES
    }
    norm_drive = os.path.normpath(drive)
    # v1.12.8：与 os.walk 版逐条等价，但改用 _scan_entries 的 DirEntry.stat()
    # 一次取得文件大小与重解析点属性，省掉每文件 is_reparse + getsize 两次 stat。
    # JUNK_SCAN_SKIP_DIRS 是按目录名剪枝的独立规则，通过 skip_dir_names 透传；
    # max_depth=64 远超 Windows 常规路径上限，等价于 os.walk 的无深度限制遍历。
    for fp, st in iter_file_stats(drive, cancel, max_depth=64,
                                  skip_dir_names=JUNK_SCAN_SKIP_DIRS):
        if cancel():
            break
        fn = os.path.basename(fp)
        if fn.lower() in SKIP_LARGE_FILE_NAMES:
            continue
        rule = _junk_rule_for(fn)
        if rule is None:
            continue
        if st is None:
            continue  # 与旧 getsize 抛 OSError 时跳过一致
        b = buckets[rule["name"]]
        b["size"] += st.st_size
        b["count"] += 1
        b["files"].append(fp)
        # 复现 os.walk 第一层 root 原样：drive 带尾斜杠时 dirname(fp) 会少一个斜杠
        root = os.path.dirname(fp)
        if root == norm_drive:
            root = drive
        b["roots"].add(root)
        if progress and b["count"] % 200 == 0:
            progress(f"正在查找：{rule['name']}（{b['count']} 个文件）")
    items: list[ScanItem] = []
    for r in JUNK_FILE_RULES:
        if progress:
            progress(f"正在统计：{r['name']}")
        b = buckets[r["name"]]
        if not b["count"]:
            continue
        items.append(ScanItem(
            path=drive, name=r["name"], category="垃圾文件",
            size=b["size"], file_count=b["count"],
            default_checked=r["checked"], note=r["note"],
            files=b["files"], risk=r["risk"], no_clean=False,
            consequence=r["consequence"], advice=r["advice"],
            consequence_short=r["short"],
            roots=sorted(b["roots"])[:8],
        ))
    return items


def scan_junk(drives, cancel, progress=None) -> list[ScanItem]:
    """按所选「扫描范围」扫描：C 盘走 14 类原逻辑，非 C 盘只扫垃圾文件。

    drives[0] 为当前选中的盘符。v1.11.0：C 盘（默认）时行为与之前完全一致，
    这 14 类路径固定位于 C 盘系统目录与当前用户目录，与所选磁盘无关；
    选择其他非 C 盘时，这些系统专有路径在目标盘上并不存在，改由
    scan_junk_files() 按垃圾文件规则扫描该盘，避免列出无意义的空类别。
    /scan 报告调用方显式传 ['C:\\']，保持历史行为不变。
    """
    target = (drives or ["C:\\"])[0]
    if not is_c_drive(target):
        return scan_junk_files(target, cancel, progress)
    items: list[ScanItem] = []
    for cat in JUNK_CATEGORIES:
        if cancel():
            break
        name = cat["name"]
        if progress:
            progress(f"正在统计：{name}")
        size = count = 0
        files: list[str] = []
        paths = _expand(cat["paths"]())
        no_clean = bool(cat.get("no_clean", False))
        for p in paths:
            if cancel():
                break
            if os.path.isdir(p) and not os.path.islink(p):
                s, c = path_stats(p, cancel)
                size += s
                count += c
                if no_clean:
                    continue  # 只统计占用，不生成任何清理目标
                if cat.get("content_only", True):
                    # 只清目录「内容」，保留目录本身（系统 / 程序依赖的关键目录）
                    try:
                        children = [os.path.join(p, e) for e in os.listdir(p)]
                    except OSError:
                        children = None  # 列举失败：退化为整目录清理
                    if children:
                        files.extend(children)
                    elif children is None:
                        files.append(p)
                    # 空目录不产生清理目标，避免虚增成功计数
                else:
                    files.append(p)
            elif os.path.isfile(p):
                # 缩略图 / 图标缓存等缓存数据库文件本身就是清理目标
                try:
                    size += os.path.getsize(p)
                    count += 1
                except OSError:
                    pass
                if not no_clean:
                    files.append(p)
        # 只列出扫描到实际内容的类别：目录不存在、或目录下没有任何文件
        # （size 与 count 均为 0）时不进入列表，避免显示一堆 0 B 的空类别。
        if size <= 0 and count <= 0:
            continue
        items.append(ScanItem(
            path=paths[0] if paths else "", name=name, category="垃圾文件",
            size=size, file_count=count, default_checked=cat["checked"],
            note=cat["note"], files=files, risk=cat["risk"], no_clean=no_clean,
            consequence=cat["consequence"], advice=cat["advice"],
            consequence_short=cat["short"],
            # 动态发现型类别（软件安装 / 更新残留）把所有命中目录交给详情面板，
            # 「位置」逐条列出可点击目录，而不是列一堆目录下的子文件。
            roots=paths if cat.get("show_roots") else [],
        ))
    return items


# Windows 内核独占 / 受保护的系统文件：无法删除 / 移动 / 送入回收站，且体积
# 通常达数 GB，列进「扫描大文件」结果只会误导用户。v1.10.2 起排除页面文件，
# v1.10.3 起补齐休眠文件与交换文件，一律不再扫描、不列表：
#   * pagefile.sys   页面文件（虚拟内存）
#   * hiberfil.sys   休眠文件（休眠 / 快速启动镜像）
#   * swapfile.sys   Modern 应用交换文件
# 按文件名（大小写不敏感）匹配，仅作用于本模块的大文件扫描；不修改
# core.iter_files / should_skip 等通用遍历，其他专清模块行为完全不受影响。
SKIP_LARGE_FILE_NAMES = {
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
}


def scan_large_files(drives, min_mb, cancel, progress=None) -> list[ScanItem]:
    """查找不小于阈值的文件，按大小降序（自动排除系统独占 / 受保护文件）。"""
    min_bytes = int(min_mb * 1024 * 1024)
    items: list[ScanItem] = []
    for drive in drives:
        if progress:
            progress(f"正在查找大文件：{drive}")
        for fp, st in iter_file_stats(drive, cancel, max_depth=32):
            if cancel():
                return items
            if os.path.basename(fp).lower() in SKIP_LARGE_FILE_NAMES:
                continue
            if st is None:
                continue  # 与旧 getsize 抛 OSError 时跳过一致
            sz = st.st_size
            if sz >= min_bytes:
                items.append(ScanItem(
                    path=fp, name=os.path.basename(fp), category="大文件",
                    size=sz, file_count=1, default_checked=False, note=fp,
                ))
                if progress:
                    progress(f"大文件: {os.path.basename(fp)}")
    items.sort(key=lambda x: x.size, reverse=True)
    return items
