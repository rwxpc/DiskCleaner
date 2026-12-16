# -*- coding: utf-8 -*-
"""DiskCleaner UI 主题与可复用组件（参考 DiskMate 风格）。"""
from __future__ import annotations
import tkinter as tk
from tkinter import ttk, font as tkfont
import json
import math
import queue
import ssl
import threading
import time
import urllib.request
import webbrowser

APP_NAME = "DiskCleaner"
VERSION = "1.13.1"  # 版本号单一来源，app.py 与侧栏共用

# v1.13.0：关于窗口的更新检查。urllib + 系统默认浏览器不依赖嵌入式网页或
# 新版 JavaScript，旧 Chromium 内核环境也能打开下载页；代理拦截 TLS 时仍可请求。
# v1.13.1：请求附带时间戳参数与 no-cache 头，绕开本机代理对 /releases/latest
# 的旧响应缓存（刚发布新版仍可能读到上一个 Release）。
GITHUB_RELEASES_API = "https://api.github.com/repos/rwxpc/DiskCleaner/releases/latest"
GITHUB_RELEASES_PAGE = "https://github.com/rwxpc/DiskCleaner/releases/latest"
UPDATE_TIMEOUT = 10

# ---------- 配色 ----------
# 主题「精密仪器」：深墨蓝控制台侧栏 + 冷白数据区（自 v1.2.0 沿用至今）。
# 侧栏与其文字色成对定义，保证深底对比度；语义色与主色同调。
C = {
    # 品牌主色（精确靛蓝）
    "primary": "#2E6BF2",
    "primary_hover": "#2459D6",
    "primary_light": "#EAF1FE",
    # 侧栏（深墨蓝控制台）
    "sidebar": "#151E32",
    "sidebar_hover": "#202C47",
    "sidebar_active": "#26395E",
    "sidebar_line": "#2B3A56",
    "sidebar_text": "#E9EEF8",
    "sidebar_sub": "#9AA8C2",
    "sidebar_mute": "#6F7D99",
    # 主区
    "bg": "#FFFFFF",
    "page_bg": "#F3F6FA",
    "card": "#FFFFFF",
    "border": "#E2E8F1",
    "text": "#172033",
    "text_sub": "#5D6A80",
    "text_mute": "#94A0B4",
    "neutral_bg": "#EDF1F7",
    "neutral_hover": "#DDE4EF",
    # 语义色
    "danger": "#E14B4B",
    "danger_hover": "#C93C3C",
    "success": "#0E9F6E",
    "success_bg": "#E7F7F0",
    "success_border": "#C4E9D8",
    "warning": "#D98816",
    "warning_bg": "#FFF4E5",
    "tip_bg": "#FFF8E8",
    "tip_fg": "#8A6D00",
    # v1.10.6 unslop：常驻提示条改为中性底 + 中性字 + 安静描边，不再用满绿高亮。
    "notice_bg": "#F7F9FC",
    "notice_fg": "#5D6A80",
    "notice_border": "#E2E8F1",
    "high_bg": "#FDECEC",
    "mid_bg": "#FFF3E2",
    "low_bg": "#E7F7F0",
    "log_bg": "#111827",
    "log_fg": "#CBD5E1",
    "white": "#FFFFFF",
}

# v1.6.0：整体收紧字阶（正文 10→9、标题 22→17、最小 8），
# 在保持中文可读性的前提下压缩主窗口所需空间。
F = {
    # v1.12.13：侧栏固定 188px，品牌字改用像素字号，避免 DPI 放大后标题被裁切。
    "logo": ("Microsoft YaHei UI", -15, "bold"),
    "logo_sub": ("Microsoft YaHei UI", -9),
    "title": ("Microsoft YaHei UI", 17, "bold"),
    # v1.12.4：扫描进度弹窗主标题专用像素字号（负 size 不随系统 DPI 放大）。
    # 原用 F["title"] 17pt：长文案「正在扫描所有本地磁盘 · 企业微信专清（360天前）」
    # 实测 532px，超出弹窗内容区 466px 被左右裁切；统一 16px 后五模块最长仅
    # 367px，配合 wraplength 兜底，完整显示且行高 / 间距零变化。不改 F["title"]
    # 本身，主窗口页面标题与清理进度窗不受影响。
    "scan_title": ("Microsoft YaHei UI", -16, "bold"),
    "detail_title": ("Microsoft YaHei UI", 12, "bold"),
    "subtitle": ("Microsoft YaHei UI", 9),
    "nav": ("Microsoft YaHei UI", 9),
    "nav_small": ("Microsoft YaHei UI", 8),
    "card_label": ("Microsoft YaHei UI", 9),
    "card_value": ("Microsoft YaHei UI", 17, "bold"),   # 仅「项目详情」数值，保持不变
    "card_unit": ("Microsoft YaHei UI", 8),
    "body": ("Microsoft YaHei UI", 9),
    "body_bold": ("Microsoft YaHei UI", 9, "bold"),
    "small": ("Microsoft YaHei UI", 8),
    "btn": ("Microsoft YaHei UI", 9, "bold"),
    # v1.10.5：头部工具栏专用像素字号（负 size），宽度不随系统 DPI 缩放放大。
    "tool_btn": ("Microsoft YaHei UI", -12, "bold"),
    # v1.10.5：统计卡片专用像素字号；_update_stats 再按真实文本统一降档。
    "stat_value": ("Microsoft YaHei UI", -18, "bold"),
    "stat_unit": ("Microsoft YaHei UI", -8),
    "pill": ("Microsoft YaHei UI", 8, "bold"),
    "admin": ("Microsoft YaHei UI", 8, "bold"),
}

# ---------- 统计卡片自适应字号（v1.10.5）----------
# 卡片固定宽度 + point 字号会随系统 DPI 缩放放大，导致数值文本被左右裁切。
# 改为像素字号（负 size）后，tkfont.Font.measure() 在 100% / 125% / 150% /
# 200% 缩放下结果完全一致；再按本轮 4 张卡片的真实文本统一降到能完整显示的
# 最大字号，做到「各种数值状态 + 各种分辨率」都不裁切、同页字号一致。
STAT_CARD_W = 180
STAT_PADX = 14
STAT_RESERVE = 6
STAT_FONT_FAMILY = "Microsoft YaHei UI"
STAT_FONT_MIN_PX = 10


def fit_stat_font(widget, pairs, card_w=STAT_CARD_W):
    """返回 4 张统计卡片统一使用的像素字号 tuple。

    pairs 为 [(数值文本, 单位文本), ...]；从 18px 粗体逐级降档，取第一个能让
    「最长数值 + 最长单位 + 内边距 + 安全余量」放进 card_w 的字号。
    负 size = 像素，不随系统 DPI 缩放变化，故结果在任意分辨率下都成立。
    """
    from tkinter import font as tkfont
    # Python 3.8 的 tkfont.Font 无 destroy()，故只创建两个对象、用 configure
    # 改 size 逐级降档；函数返回时由 __del__ 回收，兼容 3.8 ~ 3.13。
    uf = tkfont.Font(widget, family=STAT_FONT_FAMILY, size=F["stat_unit"][1])
    unit_w = max((uf.measure("  " + u) for _, u in pairs), default=0)
    budget = card_w - 2 * STAT_PADX - STAT_RESERVE - unit_w
    vf = tkfont.Font(widget, family=STAT_FONT_FAMILY, size=-18, weight="bold")
    for px in range(18, STAT_FONT_MIN_PX - 1, -1):
        vf.configure(size=-px)
        worst = max((vf.measure(v) for v, _ in pairs), default=0)
        if worst <= budget:
            return (STAT_FONT_FAMILY, -px, "bold")
    return (STAT_FONT_FAMILY, -STAT_FONT_MIN_PX, "bold")

# v1.10.6 unslop：原先 8 个符号分属勾/电话/方块/圆圈/横线/问号等不同字形族，
# 笔画与尺寸都不一致。统一为一套「方形轮廓」几何标记（同一字族、同一尺寸、
# 与文字同色），只做导航定位、不喧宾夺主。风险色不出现在图标上。
NAV_ICONS = {
    "checkup": "□", "wechat": "□", "wxwork": "□", "wps": "□",
    "junk": "□", "large": "□", "log": "□", "about": "□",
}


def setup_styles(root):
    st = ttk.Style()
    try:
        st.theme_use("clam")
    except Exception:
        pass
    st.configure("Treeview", background=C["card"], fieldbackground=C["card"],
                 foreground=C["text"], rowheight=26, borderwidth=0,
                 font=F["body"])
    st.configure("Treeview.Heading", background="#EDF2F9", foreground=C["text_sub"],
                 font=F["body_bold"], borderwidth=0, relief="flat")
    st.map("Treeview.Heading", background=[("active", C["primary_light"])])
    st.configure("Card.TFrame", background=C["card"], relief="flat")
    st.configure("TCombobox", fieldbackground=C["card"], background=C["card"],
                 foreground=C["text"], arrowcolor=C["text_sub"], borderwidth=1)
    st.configure("Horizontal.TProgressbar", background=C["primary"],
                 troughcolor="#DDE5F0", borderwidth=0, thickness=6)
    # 深墨蓝侧栏专用进度条（磁盘占用），避免浅色槽在深底上突兀
    st.configure("Sidebar.Horizontal.TProgressbar", background=C["primary"],
                 troughcolor=C["sidebar_line"], borderwidth=0, thickness=6)


def flat_btn(parent, text, command, *, bg=None, fg=None, font=None,
             padx=10, pady=4, active_bg=None, width=None):
    """扁平圆润按钮（tk.Button 实现，便于自定义配色）。"""
    bg = bg or C["primary"]
    fg = fg or C["white"]
    active_bg = active_bg or C["primary_hover"]
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg, font=font or F["btn"],
        activebackground=active_bg, activeforeground=fg, relief="flat", bd=0,
        padx=padx, pady=pady, width=width, cursor="hand2", highlightthickness=0,
    )


def outline_btn(parent, text, command, *, fg=None, border=None, font=None,
                padx=10, pady=4, active_bg=None, width=None):
    """描边按钮（v1.10.6 unslop）：白底 + 1px 静态描边 + 语义色文字。

    头部工具栏只保留「一键扫描」一个实心主色按钮；「清理选中项」降为
    危险描边（红色仍表意但不抢眼），两个全选类按钮降为中性描边。
    tk.Button 在 Windows 上用 highlightbackground + highlightthickness=1
    实现静态 hairline，bd 仍为 0，不改变 pack 几何。
    """
    fg = fg or C["text"]
    border = border or C["border"]
    active_bg = active_bg or C["neutral_bg"]
    b = tk.Button(
        parent, text=text, command=command, bg=C["card"], fg=fg,
        font=font or F["btn"], activebackground=active_bg, activeforeground=fg,
        relief="flat", bd=0, padx=padx, pady=pady, width=width,
        cursor="hand2", highlightthickness=0,
    )
    b.configure(highlightbackground=border, highlightthickness=1)
    return b


def ghost_btn(parent, text, command, *, padx=9, pady=4, font=None):
    """白底描边按钮。"""
    b = tk.Button(
        parent, text=text, command=command, bg=C["card"], fg=C["text"],
        font=font or F["body"], activebackground=C["primary_light"],
        relief="flat", bd=1, padx=padx, pady=pady, cursor="hand2",
    )
    b.configure(highlightbackground=C["border"], highlightthickness=1)
    return b


def card_frame(parent, **kw):
    """白色卡片容器（浅边框）。"""
    f = tk.Frame(parent, bg=C["card"], highlightbackground=C["border"],
                 highlightthickness=1, **kw)
    return f


class RoundButton(tk.Canvas):
    """自绘圆角按钮（参考图样式）：浅色底 + 描边 + 居中文字，可选左侧线框文件夹图标。

    用 Canvas 画圆角矩形，规避 tk.Button 在 Windows 上的直角外观。
    保持与 ghost_btn 兼容的调用方式：configure(text=..., state=...) / cget("text")。
    """

    def __init__(self, parent, text, command, *, variant="ghost",
                 folder_icon=False, height=28, font=None, width=180):
        self._variant = variant
        self._folder = folder_icon
        self._text = text
        self._command = command
        self._state = "normal"
        self._hover = False
        self._font = font or F["body"]
        if variant == "soft":       # 淡蓝底深蓝灰字（选择/取消选择）
            self._bg, self._bg_h = "#EEF3FC", "#E2EBFA"
            self._fg = "#33415C"
            self._border, self._border_h = "#D6E2F5", "#BDCFE9"
        else:                        # 白底灰字（次要按钮样式，组件库保留）
            self._bg, self._bg_h = C["card"], "#F5F8FD"
            self._fg = "#3B4963"
            self._border, self._border_h = C["border"], "#C4D2E8"
        self._disabled_bg = "#F3F5F9"
        self._disabled_fg = C["text_mute"]
        self._disabled_border = "#E5E9F0"
        tk.Canvas.__init__(self, parent, width=width, height=height,
                           bg=parent.cget("bg"), highlightthickness=0, bd=0,
                           cursor="hand2")
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Configure>", lambda e: self._redraw())

    # ---- 与 tk.Button 兼容的接口 ----
    def configure(self, **kw):
        if "text" in kw:
            self._text = kw.pop("text")
        if "state" in kw:
            self._state = kw.pop("state")
        if kw:
            tk.Canvas.configure(self, **kw)
        self._redraw()

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return tk.Canvas.cget(self, key)

    def _on_enter(self, _e):
        if self._state == "normal":
            self._hover = True
            self._redraw()

    def _on_leave(self, _e):
        self._hover = False
        self._redraw()

    def _on_click(self, _e):
        if self._state == "normal" and self._command:
            self._command()

    def _round_rect(self, x1, y1, x2, y2, r, fill, outline):
        pts = [x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
               x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
               x1, y2, x1, y2-r, x1, y1+r, x1, y1]
        self.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=1)

    def _redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 2 or h <= 2:
            return
        if self._state == "disabled":
            bg, fg, border = (self._disabled_bg, self._disabled_fg,
                              self._disabled_border)
        elif self._hover:
            bg, fg, border = (self._bg_h, self._fg, self._border_h)
        else:
            bg, fg, border = (self._bg, self._fg, self._border)
        self._round_rect(2, 2, w - 2, h - 2, 8, bg, border)
        # 量文字宽度，图标与文字整体水平居中
        tmp = self.create_text(-999, -999, text=self._text, font=self._font)
        bx = self.bbox(tmp)
        self.delete(tmp)
        tw = (bx[2] - bx[0]) if bx else 0
        icon_w = 20 if self._folder else 0
        total = icon_w + tw
        left = (w - total) / 2.0
        cy = h / 2.0
        if self._folder:
            x = left + 1
            # 线框文件夹图标：左上凸耳 + 主体（与参考图一致）
            self.create_line(x, cy - 6, x + 6, cy - 6, fill=fg, width=1)
            self.create_polygon(
                [x, cy - 6, x + 6, cy - 6, x + 8, cy - 4, x + 16, cy - 4,
                 x + 16, cy - 4, x + 16, cy + 6, x + 16, cy + 6,
                 x, cy + 6, x, cy + 6, x, cy - 6],
                outline=fg, fill="", width=1, smooth=False)
        self.create_text(left + icon_w, cy + 1, text=self._text, font=self._font,
                         fill=fg, anchor="w")


def risk_pill(parent, text, level):
    colors = {
        "低风险": (C["low_bg"], C["success"]),
        "中风险": (C["mid_bg"], C["warning"]),
        "高风险": (C["high_bg"], C["danger"]),
    }
    bg, fg = colors.get(level, (C["low_bg"], C["success"]))
    return tk.Label(parent, text=level, bg=bg, fg=fg, font=F["pill"],
                    padx=7, pady=1)


class Sidebar(tk.Frame):
    """左侧导航栏：Logo、导航、语言/版本、磁盘使用、管理员状态、版权。"""

    def __init__(self, parent, nav_items, on_nav, copyright_lines, drives=None,
                 logo_path=None, on_about=None):
        tk.Frame.__init__(self, parent, bg=C["sidebar"], width=188)
        self.pack_propagate(False)
        self.on_nav = on_nav
        self.nav_btns = {}
        self.drives = list(drives or ["C:\\", "D:\\"])
        self.logo_img = None
        if logo_path:
            try:
                self.logo_img = tk.PhotoImage(file=logo_path)
            except Exception:
                self.logo_img = None
        self._build(nav_items, copyright_lines, on_about)

    def _build(self, nav_items, copyright_lines, on_about):
        # Logo（图案与软件 icon 一致）
        logo = tk.Frame(self, bg=C["sidebar"])
        logo.pack(fill="x", padx=12, pady=(10, 6))
        if self.logo_img is not None:
            tk.Label(logo, image=self.logo_img, bg=C["sidebar"]).pack(side="left")
        else:  # 图标加载失败时回退为绘制的圆形对勾
            badge = tk.Canvas(logo, width=34, height=34, bg=C["sidebar"], highlightthickness=0)
            badge.pack(side="left")
            badge.create_oval(2, 2, 34, 34, fill=C["primary"])
            badge.create_line(10, 18, 16, 24, 25, 12, fill=C["white"], width=3,
                              capstyle="round", joinstyle="round")
        txt = tk.Frame(logo, bg=C["sidebar"])
        txt.pack(side="left", padx=8, fill="x", expand=True)
        self.brand_text = txt
        self.brand_font = tkfont.Font(family=F["logo"][0], size=F["logo"][1], weight=F["logo"][2])
        self.brand_sub_font = tkfont.Font(family=F["logo_sub"][0], size=F["logo_sub"][1])
        self.brand_label = tk.Label(txt, text="DiskCleaner", bg=C["sidebar"],
                                    fg=C["sidebar_text"], font=self.brand_font)
        self.brand_label.pack(anchor="w", fill="x")
        self.brand_sub_label = tk.Label(txt, text="磁盘清理助手", bg=C["sidebar"],
                                        fg=C["sidebar_sub"], font=self.brand_sub_font)
        self.brand_sub_label.pack(anchor="w", fill="x")
        txt.bind("<Configure>", self._fit_brand, add="+")

        # 导航（深底：未激活=侧栏底，hover=稍亮，激活=靛蓝黑底+亮字）
        for key, label, icon in nav_items:
            btn = tk.Label(self, text=f"  {icon}   {label}", bg=C["sidebar"],
                           fg=C["sidebar_sub"], font=F["nav"], anchor="w",
                           cursor="hand2", padx=12, pady=5)
            btn.pack(fill="x", padx=8, pady=1)
            btn.bind("<Button-1>", lambda e, k=key: self.on_nav(k))
            btn.bind("<Enter>", lambda e, b=btn, k=key: self._nav_hover(b, k, True))
            btn.bind("<Leave>", lambda e, b=btn, k=key: self._nav_hover(b, k, False))
            self.nav_btns[key] = btn

        # 磁盘状态标题（可滚动区，盘符较多时不挤掉底部版权信息）
        tk.Label(self, text="本机磁盘状态", bg=C["sidebar"], fg=C["sidebar_sub"],
                 font=F["body_bold"], anchor="w").pack(fill="x", padx=12, pady=(6, 2))
        self.disk_bars = {}
        disk_wrap = tk.Frame(self, bg=C["sidebar"])
        disk_wrap.pack(fill="x", padx=12)

        # v1.13.0：底部新增「检查更新」行，磁盘滚动区相应收窄 26px，
        # 让固定的 1040×580 主窗口容纳新行而不改变其它纵向间距。
        canvas = tk.Canvas(disk_wrap, bg=C["sidebar"], highlightthickness=0,
                           width=148, height=124)
        vbar = ttk.Scrollbar(disk_wrap, orient="vertical", command=canvas.yview)
        disk_holder = tk.Frame(canvas, bg=C["sidebar"])

        def sync_region():
            """按实际内容刷新滚动范围（内容增减或文字变化后调用）。"""
            try:
                canvas.update_idletasks()
                bbox = canvas.bbox("all")
                if bbox:
                    canvas.configure(scrollregion=bbox)
            except Exception:
                pass

        win_id = canvas.create_window((0, 0), window=disk_holder, anchor="nw")
        # 内部容器宽度始终跟随画布，不产生横向滚动
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win_id, width=e.width))
        disk_holder.bind("<Configure>", lambda e: sync_region())
        canvas.configure(yscrollcommand=vbar.set)
        # 先放滚动条再放画布，避免画布 expand 抢占全部横向空间把滚动条挤成 1px
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        def on_wheel(event):
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"  # 阻止事件继续传递，避免主界面误滚动

        def bind_wheel(widget):
            # 关键：滚动事件必须绑定在所有子控件上，否则悬停在文字/进度条上时滚轮失效
            widget.bind("<MouseWheel>", on_wheel)
            for child in widget.winfo_children():
                bind_wheel(child)

        canvas.bind("<MouseWheel>", on_wheel)
        for drive in self.drives:
            row = tk.Frame(disk_holder, bg=C["sidebar"])
            row.pack(fill="x", pady=(2, 0))
            lbl = tk.Label(row, text=f"{drive[0]}: 检测中…", bg=C["sidebar"],
                           fg=C["sidebar_sub"], font=F["small"], anchor="w")
            lbl.pack(fill="x")
            pb = ttk.Progressbar(row, style="Sidebar.Horizontal.TProgressbar", length=140,
                                 mode="determinate", maximum=100, value=0)
            pb.pack(fill="x", pady=(2, 0))
            total = tk.Label(row, text="", bg=C["sidebar"], fg=C["sidebar_mute"],
                             font=F["small"], anchor="w")
            total.pack(fill="x")
            self.disk_bars[drive] = (lbl, pb, total)
        bind_wheel(disk_holder)
        self._disk_canvas = canvas
        self._sync_disk_region = sync_region
        self.after_idle(sync_region)

        # 底部区域（版权 / 管理员 / 版本）
        bottom = tk.Frame(self, bg=C["sidebar"])
        bottom.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        sep = tk.Frame(bottom, bg=C["sidebar_line"], height=1)
        sep.pack(fill="x", pady=(0, 5))
        for line in copyright_lines:
            tk.Label(bottom, text=line, bg=C["sidebar"], fg=C["sidebar_sub"],
                     font=F["small"], wraplength=160, justify="left").pack(anchor="w")
        tk.Label(bottom, text="□  已获得管理员权限", bg=C["sidebar"], fg=C["success"],
                 font=F["admin"]).pack(anchor="w", pady=(4, 1))
        tk.Label(bottom, text=f"DiskCleaner {VERSION}", bg=C["sidebar"], fg=C["sidebar_mute"],
                 font=F["small"]).pack(anchor="w", pady=(3, 0))
        # v1.13.0：版本号下方的检查更新入口；点击打开关于窗口并自动检查。
        upd = tk.Frame(bottom, bg=C["sidebar"])
        upd.pack(fill="x", pady=(3, 0))
        tk.Label(upd, text="检查更新", bg=C["sidebar"], fg=C["sidebar_sub"],
                 font=F["small"]).pack(side="left")
        self.check_update_btn = tk.Button(
            upd, text="检查更新", command=on_about or (lambda: None),
            bg=C["sidebar_hover"], fg=C["sidebar_text"], font=F["small"],
            activebackground=C["sidebar_active"], activeforeground=C["white"],
            relief="flat", bd=0, highlightbackground=C["sidebar_line"],
            highlightthickness=1, padx=8, pady=1, cursor="hand2")
        self.check_update_btn.pack(side="right")

    def _fit_brand(self, event=None):
        """按侧栏真实可用宽度缩字；Tk 在高 DPI 下仍会放大负像素字号。"""
        width = max(1, self.brand_text.winfo_width() - 2)
        for label, ft, preferred, minimum in (
                (self.brand_label, self.brand_font, 15, 8),
                (self.brand_sub_label, self.brand_sub_font, 9, 7)):
            size = preferred
            while size > minimum and ft.measure(label.cget("text")) > width:
                size -= 1
            ft.configure(size=-size)

    def _nav_hover(self, btn, key, entering):
        if key == getattr(self, "active_key", None):
            return
        btn.configure(bg=C["sidebar_hover"] if entering else C["sidebar"],
                      fg=C["sidebar_text"] if entering else C["sidebar_sub"])

    def set_active(self, key):
        self.active_key = key
        for k, b in self.nav_btns.items():
            if k == key:
                b.configure(bg=C["sidebar_active"], fg=C["white"],
                            font=("Microsoft YaHei UI", 9, "bold"))
            else:
                b.configure(bg=C["sidebar"], fg=C["sidebar_sub"], font=F["nav"])

    def update_disk_usage(self, info: dict):
        """info: {'C:': (free_gb, percent, total_gb), ...}"""
        for drive, (lbl, pb, total) in self.disk_bars.items():
            d = drive[0] + ":"
            if d in info:
                free, pct, cap = info[d]
                used = cap - free
                lbl.configure(text=f"{d}  已用 {used:.0f} / {cap:.0f} GB  ({pct:.0f}%)")
                pb["value"] = pct
                total.configure(text=f"可用 {free:.1f} GB  ·  共 {cap:.0f} GB")
        self._sync_disk_region()


class AboutDialog:
    """关于窗口：打开即检查 GitHub 最新 Release，按钮按检查结果切换行为。

    工作线程只负责请求并把一个结果放进有界队列；主线程用 after(100) 轮询，
    不在子线程里调用 Tk，也不全量排空队列。系统默认浏览器负责打开链接，
    无需内嵌网页或新版 JavaScript，兼容旧 Chromium 环境。
    """

    def __init__(self, root):
        self.root = root
        self.top = tk.Toplevel(root)
        self.top.title(f"关于 {APP_NAME}")
        self.top.configure(bg=C["card"])
        self.top.resizable(False, False)
        self.top.transient(root)
        w, h = 360, 210
        x = root.winfo_rootx() + max(0, (root.winfo_width() - w) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - h) // 2)
        self.top.geometry(f"{w}x{h}+{x}+{y}")
        self.top.protocol("WM_DELETE_WINDOW", self._close)
        self.top.bind("<Escape>", lambda _e: self._close())

        self.result_q = queue.Queue(maxsize=1)
        self.state = "checking"
        self.target_url = GITHUB_RELEASES_PAGE
        self._check_id = 0

        body = tk.Frame(self.top, bg=C["card"], padx=24, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=APP_NAME, bg=C["card"], fg=C["text"],
                 font=F["title"]).pack(pady=(0, 2))
        tk.Label(body, text=f"当前版本 v{VERSION}", bg=C["card"],
                 fg=C["text_sub"], font=F["body"]).pack()
        tk.Label(body, text="开发者：任我行电脑工作室　微信号：RWXPC8",
                 bg=C["card"], fg=C["text_mute"], font=F["small"]).pack(pady=(2, 12))
        self.status = tk.Label(body, text="正在检查更新…", bg=C["card"],
                               fg=C["text_sub"], font=F["body"],
                               wraplength=300, justify="center")
        self.status.pack(fill="x", pady=(0, 12))
        self.action_btn = flat_btn(body, "检查更新", self._on_action,
                                   width=24, pady=5)
        self.action_btn.pack()
        self._start_check()

    @staticmethod
    def _normalize_version(tag):
        """GitHub tag 常见 v1.13.0，本地 VERSION 无 v 前缀。"""
        s = str(tag or "").strip()
        if s[:1].lower() == "v":
            s = s[1:].strip()
        return s

    @classmethod
    def _display_version(cls, tag):
        """状态栏统一显示单个 v 前缀，避免把 v1.13.0 拼成 vv1.13.0。"""
        s = cls._normalize_version(tag)
        return "v" + s if s else str(tag or "未知")

    @staticmethod
    def _download_url(data):
        """优先精确匹配 DiskCleaner.exe，其次任意 exe，均无则回退发布页。"""
        assets = data.get("assets") or []
        exe_assets = [a for a in assets
                      if str(a.get("name", "")).lower().endswith(".exe")]
        exact = [a for a in exe_assets
                 if str(a.get("name", "")).lower() == "diskcleaner.exe"]
        chosen = exact[0] if exact else (exe_assets[0] if exe_assets else None)
        return (((chosen or {}).get("browser_download_url")
                 or data.get("html_url") or GITHUB_RELEASES_PAGE))

    def _start_check(self):
        self._check_id += 1
        check_id = self._check_id
        self.state = "checking"
        self.target_url = GITHUB_RELEASES_PAGE
        try:
            self.result_q.get_nowait()
        except queue.Empty:
            pass
        self.action_btn.configure(text="检查更新", state="disabled")
        self.status.configure(text="正在检查更新…", fg=C["text_sub"])
        threading.Thread(target=self._request, args=(check_id,), daemon=True).start()
        self.top.after(100, self._poll_result)

    def _request(self, check_id):
        try:
            # 本机代理会缓存 api.github.com 响应；带时间参数 + no-cache 头，
            # 否则刚发布的新版本仍可能读到上一版 Release。
            url = f"{GITHUB_RELEASES_API}?t={int(time.time() * 1000)}"
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": "DiskCleaner-UpdateCheck",
                         "Cache-Control": "no-cache", "Pragma": "no-cache"})
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, timeout=UPDATE_TIMEOUT, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            tag = data.get("tag_name", "")
            same = self._normalize_version(tag) == self._normalize_version(VERSION)
            outcome = ("same" if same else "new", tag, self._download_url(data))
        except Exception as exc:
            outcome = ("error", str(exc)[:120], GITHUB_RELEASES_PAGE)
        try:
            self.result_q.put_nowait((check_id,) + outcome)
        except queue.Full:
            try:
                self.result_q.get_nowait()
                self.result_q.put_nowait((check_id,) + outcome)
            except (queue.Empty, queue.Full):
                pass

    def _poll_result(self):
        if not self.top.winfo_exists():
            return
        try:
            check_id, state, detail, url = self.result_q.get_nowait()
        except queue.Empty:
            self.top.after(100, self._poll_result)
            return
        if check_id != self._check_id:
            self.top.after(100, self._poll_result)
            return
        self.state = state
        self.target_url = url or GITHUB_RELEASES_PAGE
        if state == "same":
            self.status.configure(text=f"最新版本 {self._display_version(detail)} · 已是最新版",
                                  fg=C["success"])
            self.action_btn.configure(text="已是最新版", state="normal")
        elif state == "new":
            self.status.configure(text=f"发现新版本 {self._display_version(detail)}"
                                       f"（当前 v{VERSION}）", fg=C["primary"])
            self.action_btn.configure(text="有新版本", state="normal")
        else:
            self.status.configure(text=f"检查更新失败：{detail}", fg=C["warning"])
            self.action_btn.configure(text="检查更新失败，点击重试", state="normal")

    def _on_action(self):
        if self.state == "same":
            self._close()
        elif self.state == "new":
            try:
                webbrowser.open(self.target_url)
            except Exception:
                self.status.configure(text=f"无法打开浏览器，请访问 {GITHUB_RELEASES_PAGE}",
                                      fg=C["warning"])
        elif self.state == "error":
            self._start_check()

    def _close(self):
        self.state = "closed"
        self.top.destroy()


class StatCard(tk.Frame):
    """统计卡片：标签 + 大号数值 + 弱化单位（v1.10.6 移除装饰色点）。

    v1.10.5：数值与单位改用像素字号，并保留 Label 引用供 set_value() 复用以
    更新文本；App._update_stats 会用 fit_stat_font() 按本轮 4 张卡片的真实
    文本统一降档，保证固定宽度卡片在任何数值状态 / DPI 下都不裁切。
    v1.10.6 unslop：左上角色点只是装饰，且与「风险三色」语义重复——风险色
    只应出现在真正表示风险的地方。数值本身成为卡片唯一的亮点。
    dot_color 参数保留以兼容既有调用，但不再绘制。
    """

    def __init__(self, parent, label, value, sub, dot_color, width=STAT_CARD_W):
        tk.Frame.__init__(self, parent, bg=C["card"], highlightbackground=C["border"],
                          highlightthickness=1, width=width, height=68)
        self.pack_propagate(False)
        # v1.10.6：不再绘制装饰色点；标签上移，给数值让出更完整的呼吸空间。
        tk.Label(self, text=label, bg=C["card"], fg=C["text_sub"],
                 font=F["card_label"]).pack(anchor="w", padx=STAT_PADX,
                                            pady=(12, 0))
        row = tk.Frame(self, bg=C["card"])
        row.pack(fill="x", padx=STAT_PADX)
        self.value_lbl = tk.Label(row, text=value, bg=C["card"], fg=C["text"],
                                  font=F["stat_value"])
        self.value_lbl.pack(side="left")
        self.unit_lbl = tk.Label(row, text="  " + sub, bg=C["card"],
                                 fg=C["text_mute"], font=F["stat_unit"])
        self.unit_lbl.pack(side="left")

    def set_value(self, value, sub, font=None):
        """更新数值 / 单位；font 为本轮 4 张卡片统一算出的自适应像素字号。"""
        self.value_lbl.configure(text=value, font=font or F["stat_value"])
        self.unit_lbl.configure(text="  " + sub)


class SweepCanvas(tk.Canvas):
    """清理进度小窗里的「动态扫地」效果。

    纯 Canvas 绘制地面、碎屑、扫把与右侧回收桶：扫把随真实清理进度从左向右
    推进，沿途碎屑被扫起并飞入桶中；收集文件阶段扫把在左侧小幅往复摆动。
    """

    def __init__(self, parent, width=460, height=78):
        tk.Canvas.__init__(self, parent, width=width, height=height,
                           bg=C["card"], highlightthickness=0)
        import random
        self.W, self.H = width, height
        self._ground = height - 15
        self._x = 0.02
        self._target = 0.02
        self._idle = True
        self._dir = 1
        self._after_id = None
        self._debris = []
        # v1.7.2：动画独立持续运行标志与摆动相位。真实进度长时间不更新时，
        # 仍靠 _phase 驱动的往复微动保持画面活跃，避免被误认为卡死。
        self._running = True
        self._finished = False
        self._phase = 0.0
        self._draw_x = self._x
        self._rng = random.Random(20261120)
        self._build_scene()
        self._tick()

    def _broom_x(self, x=None):
        # 留出右侧回收桶的宽度，进度 100% 时扫把刚好停在桶左侧
        return (self._x if x is None else x) * (self.W - 70)

    def _build_scene(self):
        self.create_line(10, self._ground, self.W - 10, self._ground,
                         fill=C["border"], width=2)
        bx = self.W - 48
        self.create_polygon(bx, self._ground - 26, bx + 30, self._ground - 26,
                            bx + 26, self._ground - 2, bx + 4, self._ground - 2,
                            fill=C["primary_light"], outline=C["primary"], width=1.5)
        self.create_rectangle(bx - 3, self._ground - 30, bx + 33, self._ground - 26,
                              fill=C["primary"], outline="")
        # 碎屑用略深的柔和色，白底上才能看清「被扫走」的过程
        palette = ["#B9CDF7", "#A8B7CE", "#F3C77A", "#8FA6CC", "#CBD8F2"]
        for i in range(26):
            x = 14 + i * ((self.W - 120) / 26) + self._rng.uniform(-4, 4)
            y = self._ground - self._rng.uniform(3, 13)
            s = self._rng.uniform(3, 6)
            cid = self.create_rectangle(x, y, x + s, y + s,
                                        fill=palette[i % len(palette)], outline="")
            # 末位保存碎屑边长，供 flying 结束后复位循环复用
            self._debris.append([cid, x, y, "idle", 0, s])
        self._label = self.create_text(12, 14, anchor="w",
                                      text="正在收集待清理文件…",
                                      fill=C["text_mute"], font=F["small"])
        self._draw_broom()

    def _draw_broom(self, x=None):
        # v1.12.12：复用固定 8 个画布对象，只改坐标。旧实现每帧
        # delete("broom") + 8 次 create，30ms 一帧在长时间清理里是纯粹的
        # Tcl 命令与对象分配开销（诊断：3 万帧 CPU 0.39s -> 0.05s）。
        x, y = self._broom_x(x), self._ground
        if not getattr(self, "_broom_ids", None):
            self._broom_ids = [
                self.create_line(0, 0, 0, 0, fill=C["primary"],
                                 width=3, capstyle="round", tags="broom"),
                self.create_polygon(0, 0, 0, 0, 0, 0, 0, 0,
                                    fill=C["primary_light"],
                                    outline=C["primary"], width=1.5,
                                    tags="broom"),
            ] + [self.create_line(0, 0, 0, 0, fill=C["primary"],
                                  width=1, tags="broom") for _ in range(6)]
        ids = self._broom_ids
        self.coords(ids[0], x + 12, y - 44, x - 1, y - 13)
        self.coords(ids[1], x - 11, y - 13, x + 11, y - 13,
                    x + 14, y - 1, x - 14, y - 1)
        for k in range(6):
            bx = x - 12 + k * 5
            self.coords(ids[2 + k], bx, y - 1, bx - 1, y + 2)

    def _sweep_debris(self, bx=None):
        if bx is None:
            bx = self._broom_x()
        for d in self._debris:
            state = d[3]
            if state == "gone":
                continue
            if state == "flying":
                self.move(d[0], 3.4, -1.7)
                d[4] -= 1
                if d[4] <= 0:
                    # v1.7.2：复位到地面原位循环复用，长时间清理也持续有
                    # 碎屑被扫起，不会「扫完一遍就整幅画面死寂」。
                    self.coords(d[0], d[1], d[2],
                                d[1] + d[5], d[2] + d[5])
                    d[3] = "idle"
                    d[4] = 5  # 冷却帧，避免刚落地又被同一位置的扫把卷起
            else:  # idle
                if d[4] > 0:
                    d[4] -= 1
                elif d[1] <= bx + 10:
                    d[3] = "flying"
                    d[4] = 9

    def set_progress(self, fraction):
        """由真实清理进度驱动（0.0 ~ 1.0）。"""
        self._idle = False
        self._target = max(0.0, min(1.0, float(fraction)))

    def finish(self):
        """任务完成：定格到终点并停止动画（不再持续播放）。"""
        self._finished = True
        self._idle = False
        self._target = 1.0
        self._x = 1.0
        self._draw_x = 1.0
        try:
            self._draw_broom(1.0)
            self._sweep_debris(self._broom_x(1.0))
        except tk.TclError:
            pass
        self.stop()
        self.after(360, self._clear_all)

    def _clear_all(self):
        try:
            for d in self._debris:
                if d[3] != "gone":
                    self.delete(d[0])
                    d[3] = "gone"
            self.itemconfigure(self._label, text="✓  已清理干净")
        except tk.TclError:
            pass

    def stop(self):
        self._running = False
        try:
            if self._after_id:
                self.after_cancel(self._after_id)
        except Exception:
            pass

    def _tick(self):
        if not self._running:
            return
        try:
            if not self.winfo_exists():
                self._running = False
                return
            if self._idle:
                self._x += 0.005 * self._dir
                if self._x > 0.22:
                    self._dir = -1
                elif self._x < 0.02:
                    self._dir = 1
            else:
                self._x += (self._target - self._x) * 0.14
            # v1.7.2：叠加持续往复微动。即使真实进度长时间不变，绘制位置
            # 也不会收敛静止，动画一直播放到任务完成才由 finish() 停止。
            self._phase += 0.13
            swing = 0.05 * math.sin(self._phase)
            draw_x = max(0.02, min(0.98, self._x + swing))
            self._draw_x = draw_x
            self._draw_broom(draw_x)
            self._sweep_debris(self._broom_x(draw_x))
            if not self._idle:
                pct = int(self._x * 100)
                if pct != getattr(self, "_last_pct", -1):
                    self._last_pct = pct
                    self.itemconfigure(
                        self._label, text="清理进度 %d%%" % pct)
        except tk.TclError:
            self._running = False
            return
        self._after_id = self.after(100, self._tick)


class MagnifierCanvas(tk.Canvas):
    """扫描进度弹窗里的运动放大镜。

    镜片沿一排「文件块」左右移动，扫过的文件块被放大高亮；扫描开始时往复
    巡视，随后由真实进度驱动平滑推进，完成后定格并提示「扫描完成」。
    """

    def __init__(self, parent, width=430, height=78):
        tk.Canvas.__init__(self, parent, width=width, height=height,
                           bg=C["card"], highlightthickness=0)
        self.W, self.H = width, height
        self._x = 0.06
        self._target = 0.06
        self._idle = True
        self._dir = 1
        self._after_id = None
        self._cells = []
        # v1.7.2：与 SweepCanvas 相同，动画独立持续运行到 finish()。
        self._running = True
        self._finished = False
        self._phase = 0.0
        self._draw_x = self._x
        self._cy = height - 34
        self._r = 15
        self._build_scene()
        self._tick()

    def _mag_x(self, x=None):
        return 22 + (self._x if x is None else x) * (self.W - 70)

    def _build_scene(self):
        self.create_line(10, self.H - 14, self.W - 10, self.H - 14,
                         fill=C["border"], width=2)
        palette = ["#D7E2F7", "#C9D6EE", "#E8EDF6", "#BFD0F0"]
        for i in range(16):
            x = 14 + i * ((self.W - 40) / 16)
            y = self._cy - 6
            color = palette[i % len(palette)]
            cid = self.create_rectangle(x, y, x + 14, y + 12,
                                        fill=color, outline="")
            self._cells.append([cid, x, y, 14, color])
        self._label = self.create_text(12, 14, anchor="w", text="正在扫描…",
                                      fill=C["text_mute"], font=F["small"])
        self._draw_magnifier()

    def _draw_magnifier(self, x=None):
        # v1.12.12：复用固定 5 个画布对象，不再每帧 delete("mag") + create
        x, cy, r = self._mag_x(x), self._cy, self._r
        if not getattr(self, "_mag_ids", None):
            self._mag_ids = [
                self.create_oval(0, 0, 0, 0, fill=C["primary_light"],
                                 outline=C["primary"], width=2, tags="mag"),
            ] + [self.create_line(0, 0, 0, 0, fill=C["primary"],
                                  width=1.5, tags="mag") for _ in range(3)] + [
                self.create_line(0, 0, 0, 0, fill=C["primary"], width=4,
                                 capstyle="round", tags="mag"),
            ]
        ids = self._mag_ids
        self.coords(ids[0], x - r, cy - r, x + r, cy + r)
        for k, off in enumerate((-6, 0, 6)):
            self.coords(ids[1 + k], x - 8, cy + off * 0.7,
                        x + 8, cy + off * 0.7)
        self.coords(ids[4], x + r * 0.7, cy + r * 0.7,
                    x + r + 12, cy + r + 12)

    def _highlight(self, x):
        # v1.12.12：只在颜色真的变化时才 itemconfigure，避免每帧 16 次调用
        for c in self._cells:
            cx = c[1] + c[3] / 2
            want = C["primary"] if abs(cx - x) < 22 else c[4]
            if len(c) < 6 or c[5] != want:
                self.itemconfigure(c[0], fill=want)
                if len(c) < 6:
                    c.append(want)
                else:
                    c[5] = want

    def set_progress(self, fraction):
        """由真实扫描进度驱动（0.0 ~ 1.0），必须在主线程调用。"""
        self._idle = False
        self._target = max(0.0, min(1.0, float(fraction)))

    def finish(self):
        """任务完成：定格到终点并停止动画（不再持续播放）。"""
        self._finished = True
        self._idle = False
        self._target = 1.0
        self._x = 1.0
        self._draw_x = 1.0
        try:
            self._draw_magnifier(1.0)
            self._highlight(self._mag_x(1.0))
        except tk.TclError:
            pass
        self.stop()
        self.after(260, self._show_done)

    def _show_done(self):
        try:
            self.itemconfigure(self._label, text="✓  扫描完成")
        except tk.TclError:
            pass

    def stop(self):
        self._running = False
        try:
            if self._after_id:
                self.after_cancel(self._after_id)
        except Exception:
            pass

    def _tick(self):
        if not self._running:
            return
        try:
            if not self.winfo_exists():
                self._running = False
                return
            if self._idle:
                self._x += 0.008 * self._dir
                if self._x > 0.92:
                    self._dir = -1
                elif self._x < 0.06:
                    self._dir = 1
            else:
                self._x += (self._target - self._x) * 0.14
            # v1.7.2：进度定位之上叠加持续巡视摆动，扫描大文件等长时间
            # 无进度回调的阶段也保持运动，直到 finish() 才停止。
            self._phase += 0.13
            swing = 0.05 * math.sin(self._phase)
            draw_x = max(0.02, min(0.98, self._x + swing))
            self._draw_x = draw_x
            self._draw_magnifier(draw_x)
            self._highlight(self._mag_x(draw_x))
            if not self._idle:
                pct = int(self._x * 100)
                if pct != getattr(self, "_last_pct", -1):
                    self._last_pct = pct
                    self.itemconfigure(
                        self._label, text="扫描进度 %d%%" % pct)
        except tk.TclError:
            self._running = False
            return
        self._after_id = self.after(100, self._tick)
