"""打开文件 / 文件夹（V1.15.1 起从 `app.py` 分离）。

职责：
- `FileSelector.open()`：主界面「打开…」按钮的**唯一**入口；
- 在**播放器窗口内部**铺一个全窗口 `Frame`（不新建 Toplevel）做路径浏览，
  支持 Ctrl / Shift 混选「子文件夹 + 音频文件」；
- 顶部路径栏是可输入的 `Entry`，回车直达（目录→进入；文件→跳到所在目录并选中）；
- 底部「使用系统文件选取」：先用 `show_dialog` 问「选文件 / 选文件夹」，
  再调对应的系统对话框（系统对话框无法一次同时选两者）。

选择结果的处理也在这里：
- 选中的文件夹 → `app._add_folder()`（内部已做去重 + 后台扫描）；
- 选中的音频：只有一个且没选文件夹 → 直接加载（沿用旧「打开文件」单选行为，
  自动匹配同名 LRC）；否则全部加入插播列表并播放第一个。

**注意**：本模块顶部不得 `import app`（`app.py` 会 import 本模块，循环导入），
颜色 / 常量统一在 `__init__` 里延迟导入（同 `operation_panel.py`）。
"""

from __future__ import annotations

import os
import string
import tkinter as tk
from tkinter import filedialog, ttk

from typing import TYPE_CHECKING

import utils
from utils import slide_in, slide_out
from btn_skin import SkinButton

if TYPE_CHECKING:                    # 仅类型检查，运行时零开销
    from app import LrcPlayerApp


AUDIO_FILETYPES = [
    ("音频文件", "*.mp3 *.wav *.ogg *.flac"),
    ("所有文件", "*.*"),
]


class FileSelector:
    """「打开…」流程：窗口内全屏 Frame 浏览器 + 结果落地。"""

    def __init__(self, app: "LrcPlayerApp") -> None:
        from app import (ACCENT_COLOR, AUDIO_EXTENSIONS, BG_COLOR, DANGER_FG,
                         ENTRY_BG, FG_COLOR, SUBTLE_COLOR, TRANSLATION_COLOR)

        self.app = app
        self.root = app.root
        self.audio_exts = AUDIO_EXTENSIONS

        self.BG_COLOR = BG_COLOR
        self.FG_COLOR = FG_COLOR
        self.ACCENT_COLOR = ACCENT_COLOR
        self.SUBTLE_COLOR = SUBTLE_COLOR
        self.ENTRY_BG = ENTRY_BG
        self.DANGER_FG = DANGER_FG
        self.TIP_FG = TRANSLATION_COLOR

    # ==================================================================
    # 入口
    # ==================================================================

    def open(self) -> None:
        """主界面「打开…」按钮：弹窗口内浏览器 → 处理选择结果。"""
        app = self.app
        if app._track_switch_guard("打开"):
            return
        folders, files = self.ask()
        if not folders and not files:
            return
        self._apply(folders, files)

    # ------------------------------------------------------------------
    # 结果落地
    # ------------------------------------------------------------------

    def _apply(self, folders: list[str], files: list[str]) -> None:
        """按「先文件夹、后音频」应用选择结果（V1.15.2 约定）。

        V1.15.2：所有选中的音频先**加入默认播放列表**（按路径去重）并切到该列表；
        单个音频（且未选文件夹）直接加载，多选仍进插播队列并播第一个。
        """
        app = self.app
        for folder in folders:
            app._add_folder(folder)      # 内部已做存在性/重复检查

        if not files:
            return

        first = app._default_add_paths(files)
        app._select_default_list()       # 切到默认播放列表（高亮首项）

        # 只选了一个音频且没选文件夹 → 与旧「打开文件」单选行为一致
        if len(files) == 1 and not folders:
            path = files[0]
            if not app._load_audio_file(path):
                app.show_dialog("加载音频", "无法加载音频文件。", kind="error")
                return
            app._auto_load_lrc(path)
            app._highlight_song_index(first)
            return

        for path in files:
            app.interlude_items.append(app._make_external_item(path))
        app._refresh_interlude_list()
        app._play_next_interlude()       # 弹出队首播放，其余留在插播列表

    # ------------------------------------------------------------------
    # 初始目录
    # ------------------------------------------------------------------

    def _default_dir(self) -> str:
        """起始目录：当前选中文件夹 → 上一首音频所在目录 → 用户主目录。"""
        app = self.app
        idx = app.active_folder_index
        if (app.folder_tabs and idx is not None
                and 0 <= idx < len(app.folder_tabs)):
            path = app.folder_tabs[idx].get("path") or ""
            if path and os.path.isdir(path):
                return os.path.abspath(path)
        audio = getattr(app, "audio_path", None)
        if audio:
            folder = os.path.dirname(os.path.abspath(audio))
            if os.path.isdir(folder):
                return folder
        return os.path.abspath(os.path.expanduser("~"))

    # ------------------------------------------------------------------
    # 盘符工具（V1.15.2：地址栏 = [盘符下拉][剩余路径输入框]）
    # ------------------------------------------------------------------

    @staticmethod
    def _list_drives() -> list[str]:
        """枚举可用盘符：Windows 返回 `"C:\\\\"` 形式，其它平台返回 `/`。"""
        if os.name != "nt":
            return ["/"]
        drives: list[str] = []
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            try:
                if os.path.exists(root):
                    drives.append(root)
            except OSError:
                continue
        return drives or ["C:\\"]

    @staticmethod
    def _split_drive(path: str) -> tuple[str, str]:
        """把绝对路径拆成 `(盘符前缀, 去掉前缀的剩余路径)`。"""
        try:
            full = os.path.abspath(path)
        except (OSError, ValueError):
            full = path
        drive, tail = os.path.splitdrive(full)
        if drive:
            prefix = drive if drive.endswith(("\\", "/")) else drive + os.sep
        else:
            prefix = os.sep
        return prefix, tail.lstrip("\\/")

    # ==================================================================
    # 窗口内全屏 Frame 浏览器
    # ==================================================================

    def ask(self, exts: set[str] | None = None, title: str = "打开",
            allow_folders: bool = True,
            filetypes: list[tuple[str, str]] | None = None,
            system_title_files: str = "选择音频文件",
            system_title_folder: str = "选择文件夹") -> tuple[list[str], list[str]]:
        """展示浏览器（模态），返回 `(folders, files)`；取消返回两个空列表。

        V1.15.6：可选参数化，供主题导入（只要 `.json`、不选文件夹）复用同一界面：
        - `exts`：文件扩展名集合（默认音频扩展名）；
        - `title`：标题文字；
        - `allow_folders`：是否允许把文件夹作为结果（False 时未选中返回空）；
        - `filetypes`：系统对话框的文件类型过滤。
        """
        app = self.app
        root = self.root
        px = app._px
        if getattr(app, "_closing", False):
            return [], []                # 正在关窗（V1.15.12）
        exts = self.audio_exts if exts is None else exts
        filetypes = AUDIO_FILETYPES if filetypes is None else filetypes

        cur = {"dir": self._default_dir()}
        result: dict = {"folders": [], "files": [], "ok": False,
                        "system": None}

        done = tk.BooleanVar(master=root, value=False)
        prev_dialog_open = getattr(app, "_dialog_open", False)
        app._dialog_open = True

        # ---------- 全窗口遮罩 Frame（不新建窗口） ----------
        overlay = tk.Frame(root, bg=self.BG_COLOR)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.lift()

        # ---------- 标题行 ----------
        head = tk.Frame(overlay, bg=self.BG_COLOR)
        head.pack(fill="x", padx=px(18), pady=(px(14), px(6)))
        tk.Label(head, text=title, bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=app.title_font, anchor="w").pack(side="left")

        # ---------- 地址栏：[盘符下拉][剩余路径输入框]（V1.15.2） ----------
        path_bar = tk.Frame(overlay, bg=self.BG_COLOR)
        path_bar.pack(fill="x", padx=px(18))

        drive_values = self._list_drives()
        drive_var = tk.StringVar(value=drive_values[0] if drive_values else "")
        drive_box = ttk.Combobox(
            path_bar, textvariable=drive_var, values=drive_values,
            state="readonly", width=6, font=app.info_font)
        drive_box.pack(side="left")

        path_var = tk.StringVar(value="")
        path_entry = tk.Entry(
            path_bar, textvariable=path_var, bg=self.ENTRY_BG, fg=self.FG_COLOR,
            insertbackground=self.FG_COLOR, font=app.info_font,
            relief="flat", highlightthickness=1,
            highlightbackground=self.SUBTLE_COLOR,
            highlightcolor=self.ACCENT_COLOR)
        path_entry.pack(side="left", fill="x", expand=True,
                        ipady=px(4), ipadx=px(6), padx=(px(8), 0))

        msg_var = tk.StringVar(value="")
        msg_lbl = tk.Label(overlay, textvariable=msg_var, bg=self.BG_COLOR,
                           fg=self.TIP_FG, font=app.button_font_sm, anchor="w")
        msg_lbl.pack(fill="x", padx=px(18))

        # ---------- 提示 ----------
        tk.Label(
            overlay,
            text="Ctrl 点选多个 / Shift 连选；双击文件夹进入、双击文件直接打开；可混选"
            if allow_folders else
            "Ctrl 点选多个 / Shift 连选；双击文件夹进入、双击文件直接选中",
            bg=self.BG_COLOR, fg=self.TIP_FG, font=app.button_font_sm,
            anchor="w").pack(fill="x", padx=px(18), pady=(px(2), 0))

        # ---------- 列表 ----------
        list_row = tk.Frame(overlay, bg=self.BG_COLOR)
        list_row.pack(fill="both", expand=True,
                      padx=px(18), pady=(px(8), 0))
        lb = tk.Listbox(
            list_row, bg=self.BG_COLOR, fg=self.FG_COLOR, font=app.list_font,
            selectbackground=self.ACCENT_COLOR,
            selectforeground=self.BG_COLOR,
            highlightthickness=0, relief="flat", activestyle="none",
            exportselection=False, selectmode="extended")
        lb.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_row, command=lb.yview,
                           style="LRC.Vertical.TScrollbar")
        sb.pack(side="right", fill="y")
        lb.config(yscrollcommand=sb.set)

        # ---------- 底部按钮条 ----------
        bar = tk.Frame(overlay, bg=self.BG_COLOR)
        bar.pack(fill="x", padx=px(18), pady=(px(10), px(14)))

        btn_flat = dict(bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
                        activebackground=self.ACCENT_COLOR,
                        activeforeground=self.BG_COLOR,
                        relief="flat", bd=0, padx=px(12), pady=px(5),
                        font=app.button_font_sm)
        btn_primary = dict(bg=self.ACCENT_COLOR, fg=self.BG_COLOR,
                           activebackground=self.FG_COLOR,
                           activeforeground=self.BG_COLOR,
                           relief="flat", bd=0, padx=px(16), pady=px(5),
                           font=app.button_font_sm)

        # entries 与 Listbox 行**一一对应**（(kind, path)：up/dir/file）
        entries: list[tuple[str, str]] = []

        # ---------------- 列表刷新 ----------------
        def refresh() -> None:
            msg_var.set("")
            prefix, tail = self._split_drive(cur["dir"])
            values = list(drive_box.cget("values"))
            if prefix and prefix not in values:
                values.insert(0, prefix)
                drive_box.config(values=values)
            drive_var.set(prefix)
            path_var.set(tail)
            lb.delete(0, "end")
            entries.clear()

            parent = os.path.dirname(cur["dir"])
            if parent and parent != cur["dir"]:
                entries.append(("up", parent))
                lb.insert("end", "..")

            try:
                names = os.listdir(cur["dir"])
            except OSError:
                names = []
            try:
                dirs = sorted(
                    n for n in names
                    if os.path.isdir(os.path.join(cur["dir"], n)))
            except OSError:
                dirs = []
            files = sorted(
                n for n in names
                if os.path.splitext(n)[1].lower() in exts
                and os.path.isfile(os.path.join(cur["dir"], n)))

            for name in dirs:
                entries.append(("dir", os.path.join(cur["dir"], name)))
                lb.insert("end", name + os.sep)
            for name in files:
                entries.append(("file", os.path.join(cur["dir"], name)))
                lb.insert("end", name)
            if not entries:
                lb.insert("end", "（空文件夹）")

        def select_file(target: str) -> bool:
            """在当前列表中选中某个音频文件（路径输入框回车用）。"""
            key = os.path.normcase(os.path.abspath(target))
            for i, (kind, path) in enumerate(entries):
                if kind == "file" and os.path.normcase(path) == key:
                    lb.selection_clear(0, "end")
                    lb.selection_set(i)
                    lb.see(i)
                    return True
            return False

        # ---------------- 导航 ----------------
        def go(path: str) -> None:
            if os.path.isdir(path):
                cur["dir"] = os.path.abspath(path)
                refresh()

        def go_up() -> None:
            parent = os.path.dirname(cur["dir"])
            if parent and parent != cur["dir"]:
                go(parent)

        closing = {"on": False}

        def _close(ok: bool = False, system: str | None = None) -> None:
            """关闭界面：先播退场动画（下滑 + 渐隐），播完再销毁并结束模态。"""
            if closing["on"]:
                return
            closing["on"] = True
            result["ok"] = ok
            result["system"] = system

            def _after_close() -> None:
                try:
                    overlay.destroy()
                except tk.TclError:
                    pass
                try:
                    done.set(True)
                except tk.TclError:
                    pass

            slide_out(root, overlay, on_done=_after_close)

        def on_path_enter(_event: tk.Event | None = None) -> None:
            """地址栏回车：目录→进入；文件→跳到所在目录并选中（V1.15.2）。"""
            raw = path_var.get().strip().strip('"')
            if not raw:
                refresh()
                return
            # 粘贴了完整路径（含盘符/UNC）→ 以其为准；否则拼当前盘符
            drive, _tail = os.path.splitdrive(raw)
            if drive:
                target = os.path.abspath(raw)
            else:
                prefix = drive_var.get() or ""
                target = os.path.abspath(
                    os.path.join(prefix, raw.lstrip("\\/")))
            if os.path.isdir(target):
                go(target)
                return
            if os.path.isfile(target):
                folder = os.path.dirname(target)
                if os.path.isdir(folder):
                    cur["dir"] = folder
                    refresh()
                    if select_file(target):
                        msg_var.set("")
                    else:
                        msg_var.set("已跳到所在目录，但该文件不是支持的格式")
                    return
            msg_var.set("路径不存在或无法访问：" + raw)

        def on_drive_change(_event: tk.Event | None = None) -> None:
            """切换盘符 → 导航到该盘根目录。"""
            target = drive_var.get()
            if target:
                go(target)

        def activate(idx: int) -> None:
            """双击 / 回车：文件夹进入，音频直接打开。"""
            if idx < 0 or idx >= len(entries):
                return
            kind, path = entries[idx]
            if kind in ("up", "dir"):
                go(path)
            else:
                result["files"] = [path]
                _close(True)

        def on_double_click(event: tk.Event) -> None:
            try:
                idx = lb.nearest(event.y)
            except tk.TclError:
                return
            activate(idx)

        def on_list_return(_event: tk.Event | None = None) -> str:
            sel = lb.curselection()
            if sel:
                activate(sel[0])
            return "break"

        # ---------------- 确定 / 取消 ----------------
        def on_ok() -> None:
            folders: list[str] = []
            files: list[str] = []
            for i in lb.curselection():
                if i >= len(entries):
                    continue
                kind, path = entries[i]
                if kind == "dir":
                    folders.append(path)
                elif kind == "file":
                    files.append(path)
            if not folders and not files:
                if not allow_folders:
                    msg_var.set("请在列表中选择文件")
                    return
                folders = [cur["dir"]]      # 未选中任何子项 → 用当前目录
            result["folders"] = folders
            result["files"] = files
            _close(True)

        def on_system_pick() -> None:
            """使用系统对话框选取。

            V1.15.6：选完「文件/文件夹」后**先退出本界面**（销毁遮罩、结束模态），
            系统对话框由 `ask()` 在界面关闭后再弹出（避免系统对话框叠在本界面上）；
            系统对话框被取消时直接结束本次打开（用户约定：不回到本界面）。
            """
            choice = app.show_dialog(
                "使用系统文件选取",
                "系统对话框一次只能选一种。\n要选取什么？"
                if allow_folders else "使用系统文件对话框选择文件？",
                kind="question",
                buttons=((("选择文件", "files"),
                          ("选择文件夹", "folder"),
                          ("取消", "cancel")) if allow_folders else
                         (("选择文件", "files"), ("取消", "cancel"))),
            )
            app._dialog_open = True         # show_dialog 关闭时复位过，重新占位
            if choice == "files":
                _close(False, system="files")
            elif choice == "folder":
                _close(False, system="folder")
            else:
                try:
                    path_entry.focus_set()
                except tk.TclError:
                    pass

        SkinButton(bar, text="上一级", command=go_up,
                   **btn_flat).pack(side="left")
        SkinButton(bar, text="使用系统文件选取", command=on_system_pick,
                   **btn_flat).pack(side="left", padx=(px(8), 0))
        SkinButton(bar, text="确定", command=on_ok,
                   **btn_primary).pack(side="right")
        SkinButton(bar, text="取消", command=lambda: _close(False),
                   **btn_flat).pack(side="right", padx=(0, px(8)))
        # 顶欄 × 关闭按钮不用皮肤（V1.15.14）
        SkinButton(head, text="×", command=lambda: _close(False),
                  no_skin=True,
                  bg=self.BG_COLOR, fg=self.FG_COLOR,
                  activebackground=self.SUBTLE_COLOR,
                  activeforeground=self.DANGER_FG, relief="flat", bd=0,
                  padx=px(8), pady=0,
                  font=app.button_font).pack(side="right")

        path_entry.bind("<Return>", on_path_enter)
        drive_box.bind("<<ComboboxSelected>>", on_drive_change)
        lb.bind("<Double-Button-1>", on_double_click)
        lb.bind("<Return>", on_list_return)

        esc_bind = root.bind("<Escape>", lambda e: _close(False), add="+")

        slide_in(root, overlay)      # 进场动画：由下向上滑入 + 控件渐显（V1.15.7）
        refresh()
        utils.modal_wait_begin(done)     # V1.15.12：关窗时能放行
        try:
            lb.focus_set()
            root.wait_variable(done)
        except tk.TclError:
            pass
        finally:
            utils.modal_wait_end(done)
            try:
                root.unbind("<Escape>", esc_bind)
            except Exception:
                pass
            try:
                overlay.destroy()
            except tk.TclError:
                pass
            app._dialog_open = prev_dialog_open

        if not result["ok"]:
            sys_pick = result.get("system")
            if sys_pick == "files":
                app._dialog_open = True
                try:
                    picked = filedialog.askopenfilenames(
                        parent=root, title=system_title_files,
                        filetypes=filetypes)
                    return [], [p for p in (picked or []) if p]
                finally:
                    app._dialog_open = prev_dialog_open
            elif sys_pick == "folder":
                app._dialog_open = True
                try:
                    folder = filedialog.askdirectory(
                        parent=root, title=system_title_folder)
                    return ([folder] if folder else []), []
                finally:
                    app._dialog_open = prev_dialog_open
            return [], []
        return (list(result["folders"]),      # type: ignore[arg-type]
                list(result["files"]))        # type: ignore[arg-type]
