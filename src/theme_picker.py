"""主题选择界面（V1.15.6）。

独立全窗口 `Frame`（不新建 Toplevel；模态用 `wait_variable`，与 `show_dialog` /
`FileSelector` 同一套做法）：

```
┌──────────────────────────────────────────────────────────┐
│ 主题                                                      │
├───────────────┬──────────────────────────────────────────┤
│ 星夜蓝        │                                          │
│ 护眼绿        │            预览（示例控件 + 色块）        │
│ 浅色          │    不可用时改为显示缺失/无效字段          │
│ 紫夜          │                                          │
│ 暖棕          ├──────────────────────────────────────────┤
│               │ [重命名] [打开文件夹] [删除]              │
│ [ 导入 ]      │                                          │
├───────────────┴──────────────────────────────────────────┤
│ 提示文字                                      [取消] [确定] │
└──────────────────────────────────────────────────────────┘
```

- 内置主题「星夜蓝」不可重命名/删除（两个按钮置灰）；
- 「导入」复用 `select_file.FileSelector`（只显示 `.json`）：
  逐个检查可用性 → 可用/字段缺失的拷入 `_internal/theme/`，缺 `name` / 解析失败的不拷入；
  同名冲突逐个弹窗询问（覆盖 / 改名保留 / 跳过 / 取消导入），可勾选「为之后所有冲突应用」；
- 「重命名」可同改显示名（json 的 `name`）与文件名（key）；
- 「删除」给出红色确认警告（`show_dialog(kind="error")`）。

**注意**：本模块顶部不得 `import app`（`app.py` 会 import 本模块，循环导入），
颜色常量统一在 `__init__` 里延迟导入（同 `operation_panel.py` / `select_file.py`）。
"""

from __future__ import annotations

import json
import os
import shutil
import tkinter as tk
from tkinter import colorchooser, ttk
from typing import TYPE_CHECKING

import btn_skin
import theme
import utils
from select_file import FileSelector
from btn_skin import SkinButton
from utils import slide_in, slide_out

# 主题编辑项的中文名（V1.15.11，顺序同 theme.FIELDS）
FIELD_LABELS: dict[str, str] = {
    "bg": "背景",
    "fg": "正文文字",
    "accent": "强调色",
    "subtle": "次要底色",
    "translation": "翻译文字",
    "missing": "缺失文字",
    "entry_bg": "输入框底色",
    "accent_dark": "强调色·深",
    "danger_bg": "危险底色",
    "danger_fg": "危险文字",
    "success_bg": "成功底色",
    "success_fg": "成功文字",
    "disabled_fg": "置灰文字",
    "footer_fg": "底部信息",
    "dialog_info_bg": "信息弹窗底色",
    "dialog_success_bg": "成功弹窗底色",
    "dialog_success_fg": "成功弹窗文字",
    "dialog_warning_bg": "警告弹窗底色",
    "dialog_warning_fg": "警告弹窗文字",
    "dialog_error_bg": "错误弹窗底色",
    "dialog_error_fg": "错误弹窗文字",
}

if TYPE_CHECKING:                    # 仅类型检查，运行时零开销
    from app import LrcPlayerApp


_BAD_NAME_CHARS = '\\/:*?"<>|'


def _unique_key(base: str, taken: set[str]) -> str:
    """为冲突文件名生成不重复的 key：`base_2`、`base_3`…（`taken` 为小写集合）。"""
    i = 2
    while f"{base}_{i}".lower() in taken:
        i += 1
    return f"{base}_{i}"


class ThemePicker:
    """主题选择界面。`open()` 返回用户确定的主题 key（取消返回 None）。"""

    def __init__(self, app: "LrcPlayerApp") -> None:
        from app import (ACCENT_COLOR, BG_COLOR, DANGER_FG, DISABLED_FG,
                         ENTRY_BG, FG_COLOR, SUBTLE_COLOR, SUCCESS_FG,
                         TRANSLATION_COLOR)

        self.app = app
        self.root = app.root

        self.BG_COLOR = BG_COLOR
        self.FG_COLOR = FG_COLOR
        self.ACCENT_COLOR = ACCENT_COLOR
        self.SUBTLE_COLOR = SUBTLE_COLOR
        self.ENTRY_BG = ENTRY_BG
        self.DANGER_FG = DANGER_FG
        self.DISABLED_FG = DISABLED_FG
        self.SUCCESS_FG = SUCCESS_FG
        self.TIP_FG = TRANSLATION_COLOR

        self._depth = 0      # 嵌套弹窗层数：>0 时 Esc 不关闭本界面

    # ==================================================================
    # 嵌套弹窗（记录层数，避免 Esc 穿透）
    # ==================================================================

    def _show(self, *args, **kwargs) -> str:
        """调用 `app.show_dialog`（保持本界面的 `_dialog_open` 占位）。"""
        self._depth += 1
        try:
            return self.app.show_dialog(*args, **kwargs)
        finally:
            self._depth = max(0, self._depth - 1)
            self.app._dialog_open = True

    def _show_checked(self, *args, **kwargs) -> tuple[str, bool]:
        """调用 `app.show_dialog_checked`（带复选框的弹窗）。"""
        self._depth += 1
        try:
            return self.app.show_dialog_checked(*args, **kwargs)
        finally:
            self._depth = max(0, self._depth - 1)
            self.app._dialog_open = True

    # ==================================================================
    # 入口
    # ==================================================================

    def open(self) -> str | None:
        """弹全窗口主题界面（模态），返回确定的主题 key；取消返回 None。"""
        app = self.app
        root = self.root
        px = app._px
        if getattr(app, "_closing", False):
            return None                  # 正在关窗（V1.15.12）
        theme.scan()

        result: dict = {"key": None}
        done = tk.BooleanVar(master=root, value=False)
        prev_dialog_open = getattr(app, "_dialog_open", False)
        app._dialog_open = True

        # ---------- 全窗口遮罩 Frame ----------
        overlay = tk.Frame(root, bg=self.BG_COLOR)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.lift()

        state: dict = {"key": None}

        # ---------- 标题行 ----------
        head = tk.Frame(overlay, bg=self.BG_COLOR)
        head.pack(fill="x", padx=px(18), pady=(px(14), px(6)))
        tk.Label(head, text="主题", bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=app.title_font, anchor="w").pack(side="left")

        # ---------- 主体：左列表 / 右预览 ----------
        body = tk.Frame(overlay, bg=self.BG_COLOR)
        body.pack(fill="both", expand=True, padx=px(18), pady=(px(6), 0))

        left = tk.Frame(body, bg=self.BG_COLOR)
        left.pack(side="left", fill="y")

        # 主题树（V1.15.10：tk.Listbox → ttk.Treeview，子文件夹可展开/折叠）
        # 样式：无边框/无表头（show="tree"）、深色底与主题同色，选中高亮 = ACCENT
        _style = "LRC.Theme.Treeview"
        try:
            _sty = ttk.Style()
            _sty.configure(
                _style, background=self.BG_COLOR,
                fieldbackground=self.BG_COLOR, foreground=self.FG_COLOR,
                font=app.list_font,
                rowheight=app.list_font.metrics("linespace") + px(6),
                borderwidth=0, relief="flat",
                bordercolor=self.BG_COLOR, lightcolor=self.BG_COLOR,
                darkcolor=self.BG_COLOR)
            _sty.map(_style,
                     background=[("selected", self.ACCENT_COLOR)],
                     foreground=[("selected", self.BG_COLOR)])
        except tk.TclError:
            pass
        lb = ttk.Treeview(
            left, columns=(), show="tree", style=_style, height=12,
            selectmode="browse")
        try:
            _char_w = max(7, app.list_font.measure("0"))
        except Exception:
            _char_w = 10
        # 左侧列表加宽 1 倍（V1.15.10：原 Listbox width=18 字符 → 36 字符）
        lb.column("#0", width=_char_w * 36, stretch=True)
        lb.pack(side="top", fill="both", expand=True)
        # iid → ("folder", 相对路径) / ("theme", 主题 key)
        nodes: dict[str, tuple[str, str]] = {}

        right = tk.Frame(body, bg=self.BG_COLOR)
        right.pack(side="left", fill="both", expand=True, padx=(px(14), 0))

        preview = tk.Frame(right, bg=self.BG_COLOR, highlightthickness=1,
                           highlightbackground=self.SUBTLE_COLOR)
        preview.pack(fill="both", expand=True)

        act = tk.Frame(right, bg=self.BG_COLOR)
        act.pack(fill="x", pady=(px(8), 0))

        # ---------- 底部按钮条 ----------
        bar = tk.Frame(overlay, bg=self.BG_COLOR)
        bar.pack(fill="x", padx=px(18), pady=(px(10), px(14)))

        btn_flat = dict(bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
                        activebackground=self.ACCENT_COLOR,
                        activeforeground=self.BG_COLOR,
                        relief="flat", bd=0, padx=px(12), pady=px(5),
                        font=app.button_font_sm,
                        disabledforeground=self.DISABLED_FG)
        btn_primary = dict(bg=self.ACCENT_COLOR, fg=self.BG_COLOR,
                           activebackground=self.FG_COLOR,
                           activeforeground=self.BG_COLOR,
                           relief="flat", bd=0, padx=px(16), pady=px(5),
                           font=app.button_font_sm)
        btn_danger = dict(bg=self.SUBTLE_COLOR, fg=self.DANGER_FG,
                          activebackground=self.DANGER_FG,
                          activeforeground=self.BG_COLOR,
                          relief="flat", bd=0, padx=px(12), pady=px(5),
                          font=app.button_font_sm,
                          disabledforeground=self.DISABLED_FG)

        msg_var = tk.StringVar(value="选择一个主题后点「确定」，重启后生效")

        closing = {"on": False}

        def _close(ok: bool = False) -> None:
            if closing["on"]:
                return
            closing["on"] = True
            result["key"] = state["key"] if ok else None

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

        # ---------- 预览：左下角主题描述（V1.15.9） ----------
        def _bind_wrap(container: tk.Misc, label: tk.Label, reserve: int) -> None:
            """让 label 的换行宽度随容器宽度变化（V1.15.9）。"""
            def _on_cfg(event, lbl=label):
                try:
                    new = max(px(120), int(event.width) - reserve)
                    if int(float(lbl.cget("wraplength") or 0)) != new:
                        lbl.config(wraplength=new)
                except (tk.TclError, ValueError):
                    pass

            container.bind("<Configure>", _on_cfg, add="+")

        def _add_description(box: tk.Frame, desc: str, fg: str) -> None:
            """在预览框内部左下角显示主题描述（无描述 → 不显示也不占位）。"""
            if not desc:
                return
            lbl = tk.Label(box, text=desc, bg=box.cget("bg"), fg=fg,
                           font=app.button_font_sm, justify="left",
                           anchor="w")
            # 先 pack(side="bottom") 预留底部空间 → 其余内容从顶部排下来
            lbl.pack(side="bottom", anchor="w", pady=(px(12), 0))
            _bind_wrap(box, lbl, px(14) * 2)

        # ---------- 预览：不可用主题（显示缺失字段） ----------
        def build_missing(pv: tk.Frame, key: str, missing: list[str]) -> None:
            pv.configure(bg=self.BG_COLOR, highlightbackground=self.DANGER_FG)
            box = tk.Frame(pv, bg=self.BG_COLOR, padx=px(14), pady=px(12))
            box.pack(fill="both", expand=True)
            _add_description(box, theme.description(key), self.TIP_FG)
            tk.Label(box, text=f"主题「{theme.label(key)}」不可用",
                     bg=self.BG_COLOR, fg=self.DANGER_FG,
                     font=app.title_font, anchor="w").pack(fill="x")
            tk.Label(box, text="缺少或包含无效字段：", bg=self.BG_COLOR,
                     fg=self.DANGER_FG, font=app.info_font,
                     anchor="w").pack(fill="x", pady=(px(8), 0))
            tk.Label(box, text=theme.format_fields(missing), bg=self.BG_COLOR,
                     fg=self.DANGER_FG, font=app.info_font,
                     justify="left", anchor="nw").pack(fill="x", pady=(px(4), 0))
            path = theme.path_of(key)
            tk.Label(box, text="文件：" + path, bg=self.BG_COLOR, fg=self.TIP_FG,
                     font=app.button_font_sm, anchor="w", justify="left",
                     wraplength=px(460)).pack(fill="x", pady=(px(12), 0))
        # ---------- 预览：示例控件 + 弹窗色块 ----------
        def build_swatch(pv: tk.Frame, key: str, pal: dict | None = None,
                         label: str | None = None,
                         desc: str | None = None) -> None:
            """画示例预览（V1.15.11：`pal/label/desc` 可覆盖 —— 编辑时实时预览用）。"""
            pal = pal if pal is not None else theme.PALETTES[key]
            label = label if label is not None else theme.label(key)
            if desc is None:
                desc = theme.description(key)
            pv.configure(bg=pal["bg"], highlightbackground=pal["subtle"])
            box = tk.Frame(pv, bg=pal["bg"], padx=px(14), pady=px(12))
            box.pack(fill="both", expand=True)
            _add_description(box, desc, pal["translation"])   # 左下角描述（V1.15.9）

            tk.Label(box, text=f"示例界面 · {label}", bg=pal["bg"],
                     fg=pal["translation"], font=app.button_font_sm,
                     anchor="w").pack(fill="x")

            row = tk.Frame(box, bg=pal["bg"])
            row.pack(fill="x", pady=(px(6), 0))
            skin_labels: list = []        # 预览示例按钮（V1.15.13 贴按钮皮肤）
            tk.Label(row, text="歌词 / 正文文字", bg=pal["bg"], fg=pal["fg"],
                     font=app.title_font, anchor="w").pack(side="left")
            _lbl = tk.Label(row, text="按钮", bg=pal["accent"], fg=pal["bg"],
                            font=app.button_font_sm, padx=px(10), pady=px(2))
            _lbl.pack(side="right")
            skin_labels.append(_lbl)
            _lbl = tk.Label(row, text="重置", bg=pal["accent_dark"], fg=pal["fg"],
                            font=app.button_font_sm, padx=px(10), pady=px(2))
            _lbl.pack(side="right", padx=(0, px(6)))
            skin_labels.append(_lbl)

            tk.Label(box, text="翻译 / 次要文字", bg=pal["bg"],
                     fg=pal["translation"], font=app.info_font,
                     anchor="w").pack(fill="x", pady=(px(8), 0))
            tk.Label(box, text="缺失 / 未找到", bg=pal["bg"], fg=pal["missing"],
                     font=app.info_font, anchor="w").pack(fill="x", pady=(px(2), 0))

            tk.Label(box, text="输入框文字", bg=pal["entry_bg"], fg=pal["fg"],
                     font=app.info_font, anchor="w", padx=px(8),
                     pady=px(3)).pack(fill="x", pady=(px(8), 0))

            brow = tk.Frame(box, bg=pal["bg"])
            brow.pack(fill="x", pady=(px(8), 0))
            _lbl = tk.Label(brow, text="置灰按钮", bg=pal["subtle"],
                            fg=pal["disabled_fg"], font=app.button_font_sm,
                            padx=px(10), pady=px(2))
            _lbl.pack(side="left")
            skin_labels.append(_lbl)
            _lbl = tk.Label(brow, text="成功", bg=pal["success_bg"],
                            fg=pal["success_fg"], font=app.button_font_sm,
                            padx=px(10), pady=px(2))
            _lbl.pack(side="left", padx=(px(6), 0))
            skin_labels.append(_lbl)
            _lbl = tk.Label(brow, text="危险", bg=pal["danger_bg"],
                            fg=pal["danger_fg"], font=app.button_font_sm,
                            padx=px(10), pady=px(2))
            _lbl.pack(side="left", padx=(px(6), 0))
            skin_labels.append(_lbl)
            tk.Label(brow, text="底部信息", bg=pal["bg"], fg=pal["footer_fg"],
                     font=app.button_font_sm).pack(side="right")
            # 预览示例按钮贴该主题的按钮皮肤（V1.15.13：同名 zip 存在时）
            _skin_zip = theme.skin_path(key)
            for _lbl in skin_labels:
                try:
                    btn_skin.attach(_lbl, _skin_zip)
                except Exception:
                    pass

            tk.Label(box, text="弹窗配色", bg=pal["bg"], fg=pal["fg"],
                     font=app.button_font_sm, anchor="w").pack(fill="x",
                                                                pady=(px(12), 0))
            grid = tk.Frame(box, bg=pal["bg"])
            grid.pack(fill="x", pady=(px(4), 0))
            dlg_items = (
                ("信息", pal["dialog_info_bg"], pal["accent"]),
                ("成功", pal["dialog_success_bg"], pal["dialog_success_fg"]),
                ("警告", pal["dialog_warning_bg"], pal["dialog_warning_fg"]),
                ("错误", pal["dialog_error_bg"], pal["dialog_error_fg"]),
            )
            for i, (text, bg, fg) in enumerate(dlg_items):
                tk.Label(grid, text=text, bg=bg, fg=fg, font=app.button_font_sm,
                         padx=px(10), pady=px(6)).grid(
                    row=0, column=i, sticky="ew",
                    padx=(0 if i == 0 else px(6), 0))
                grid.grid_columnconfigure(i, weight=1)

        # ---------- 列表刷新 / 选中 / 预览 ----------
        def show_selected() -> None:
            key = state.get("key")
            for w in preview.winfo_children():
                w.destroy()
            if not key:
                return
            missing = theme.missing_fields(key)
            if missing:
                build_missing(preview, key, missing)
            else:
                build_swatch(preview, key)
            builtin = (key == theme.DEFAULT_THEME)
            st = "disabled" if builtin else "normal"
            rename_btn.config(state=st)
            del_btn.config(state=st)
            edit_btn.config(state=st)

        def refresh(select_key: str | None = None) -> None:
            _build_tree()
            keys = theme.names()
            target = select_key or state.get("key") or getattr(app, "theme_name", None)
            if target not in keys:
                target = keys[0] if keys else None
            if target is not None:
                iid = "theme::" + target
                try:
                    lb.selection_set(iid)
                    lb.see(iid)
                except tk.TclError:
                    pass
                state["key"] = target
            else:
                state["key"] = None
            show_selected()

        def _build_tree() -> None:
            """重建左侧主题树（V1.15.10）。

            结构：内置主题固定最顶部 → 子文件夹（目录优先）→ 各文件夹里的主题；
            每次都重建为「全部展开」（主题页默认展开）。空文件夹也显示。
            """
            old = lb.get_children()
            if old:
                lb.delete(*old)
            nodes.clear()
            roots: dict = {"folders": {}, "themes": []}

            def ensure_folder(rel: str) -> dict:
                node = roots
                for part in [p for p in rel.split("/") if p]:
                    node = node["folders"].setdefault(
                        part, {"folders": {}, "themes": []})
                return node

            for rel in theme.folders():
                ensure_folder(rel)
            for k in theme.names():
                if k == theme.DEFAULT_THEME:
                    continue                # 内置主题单独放最顶部
                if "/" in k:
                    head, _tail = k.rsplit("/", 1)
                    ensure_folder(head)["themes"].append(k)
                else:
                    roots["themes"].append(k)

            def insert_into(parent: str, node: dict, prefix: str) -> None:
                for name in sorted(node["folders"]):
                    rel = f"{prefix}/{name}" if prefix else name
                    iid = "dir::" + rel
                    lb.insert(parent, "end", iid=iid, text=name, open=True)
                    nodes[iid] = ("folder", rel)
                    insert_into(iid, node["folders"][name], rel)
                for key in sorted(node["themes"], key=theme.label):
                    iid = "theme::" + key
                    suffix = "" if theme.is_complete(key) else "（不可用）"
                    lb.insert(parent, "end", iid=iid,
                              text=theme.label(key) + suffix)
                    nodes[iid] = ("theme", key)

            builtin_iid = "theme::" + theme.DEFAULT_THEME
            lb.insert("", "end", iid=builtin_iid,
                      text=theme.label(theme.DEFAULT_THEME))
            nodes[builtin_iid] = ("theme", theme.DEFAULT_THEME)
            insert_into("", roots, "")

        def _set_all_open(open_: bool) -> None:
            """全部展开 / 全部折叠（仅文件夹节点）。"""
            def walk(iid: str) -> None:
                for child in lb.get_children(iid):
                    try:
                        if lb.get_children(child):
                            lb.item(child, open=open_)
                    except tk.TclError:
                        pass
                    walk(child)

            walk("")

        def on_click(event: tk.Event) -> str | None:
            """单击文件夹行 → 展开/折叠；单击主题行 → 走默认选中。"""
            try:
                iid = lb.identify_row(event.y)
            except tk.TclError:
                return None
            kind, _value = nodes.get(iid or "", ("", ""))
            if kind != "folder":
                return None
            try:
                lb.item(iid, open=not bool(lb.item(iid, "open")))
            except tk.TclError:
                pass
            return "break"

        def on_select(_event: tk.Event | None = None) -> None:
            sel = lb.selection()
            if not sel:
                return
            kind, value = nodes.get(sel[0], ("", ""))
            if kind != "theme":
                return
            if value == state.get("key"):
                return                      # 同一主题（含程序化选中）
            state["key"] = value
            show_selected()

        lb.bind("<<TreeviewSelect>>", on_select)
        lb.bind("<Button-1>", on_click, add="+")

        # ---------- 重命名：内嵌模态（显示名 + 文件名） ----------
        def ask_rename(old_key: str) -> tuple[str, str] | None:
            out: dict = {"res": None}
            done2 = tk.BooleanVar(master=root, value=False)
            self._depth += 1
            ov = tk.Frame(root, bg=self.BG_COLOR)
            ov.place(x=0, y=0, relwidth=1, relheight=1)
            ov.lift()
            panel = tk.Frame(ov, bg=self.SUBTLE_COLOR, padx=px(20), pady=px(16),
                             highlightthickness=2,
                             highlightbackground=self.ACCENT_COLOR)
            panel.place(relx=0.5, rely=0.5, anchor="center")
            tk.Label(panel, text="重命名主题", bg=self.SUBTLE_COLOR,
                     fg=self.ACCENT_COLOR, font=app.title_font,
                     anchor="w").pack(fill="x")

            def _row(text: str, value: str) -> tuple[tk.Entry, tk.StringVar]:
                r = tk.Frame(panel, bg=self.SUBTLE_COLOR)
                r.pack(fill="x", pady=(px(10), 0))
                tk.Label(r, text=text, bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
                         font=app.info_font, width=7, anchor="w").pack(side="left")
                var = tk.StringVar(value=value)
                ent = tk.Entry(r, textvariable=var, bg=self.ENTRY_BG,
                               fg=self.FG_COLOR, insertbackground=self.FG_COLOR,
                               relief="flat", font=app.info_font,
                               highlightthickness=1,
                               highlightbackground=self.SUBTLE_COLOR,
                               highlightcolor=self.ACCENT_COLOR)
                ent.pack(side="left", fill="x", expand=True, ipady=px(3),
                         ipadx=px(4))
                return ent, var

            name_entry, name_var = _row("显示名", theme.label(old_key))
            old_dir, _sep, old_stem = old_key.rpartition("/")
            key_entry, key_var = _row("文件名", old_stem)
            tk.Label(panel,
                     text=((f"（所在文件夹：{old_dir}；文件名不含 .json）"
                            if old_dir else "（文件名即主题 key，不含 .json）")),
                     bg=self.SUBTLE_COLOR, fg=self.TIP_FG,
                     font=app.button_font_sm, anchor="w").pack(
                fill="x", pady=(px(4), 0))
            err_var = tk.StringVar(value="")
            tk.Label(panel, textvariable=err_var, bg=self.SUBTLE_COLOR,
                     fg=self.DANGER_FG, font=app.button_font_sm,
                     anchor="w").pack(fill="x", pady=(px(6), 0))
            btns = tk.Frame(panel, bg=self.SUBTLE_COLOR)
            btns.pack(fill="x", pady=(px(10), 0))

            closing2 = {"on": False}

            def close2() -> None:
                if closing2["on"]:
                    return
                closing2["on"] = True
                try:
                    root.unbind("<Escape>", esc2)
                except Exception:
                    pass

                def _after_close2() -> None:
                    try:
                        ov.destroy()
                    except tk.TclError:
                        pass
                    self._depth = max(0, self._depth - 1)
                    try:
                        done2.set(True)
                    except tk.TclError:
                        pass

                slide_out(root, ov, on_done=_after_close2)

            def submit(_event=None) -> str:
                new_name = name_var.get().strip()
                new_stem = key_var.get().strip()
                if not new_name:
                    err_var.set("显示名不能为空")
                    return "break"
                if not new_stem:
                    err_var.set("文件名不能为空")
                    return "break"
                if any(ch in _BAD_NAME_CHARS for ch in new_stem) \
                        or new_stem in (".", ".."):
                    err_var.set('文件名不能含 \\ / : * ? " < > |')
                    return "break"
                # 重命名保持原文件夹（V1.15.10：key = 相对路径）
                new_key = f"{old_dir}/{new_stem}" if old_dir else new_stem
                if new_key.lower() == theme.DEFAULT_THEME.lower() \
                        and old_key.lower() != theme.DEFAULT_THEME.lower():
                    err_var.set("文件名与内置主题 key 冲突")
                    return "break"
                if new_key != old_key and (
                        new_key in theme.LABELS
                        or os.path.exists(theme.path_of(new_key))):
                    err_var.set("已存在同名主题或文件，请换一个文件名")
                    return "break"
                out["res"] = (new_name, new_key)
                close2()
                return "break"

            SkinButton(btns, text="确定", command=submit,
                       **btn_primary).pack(side="right")
            SkinButton(btns, text="取消", command=close2,
                       **btn_flat).pack(side="right", padx=(0, px(8)))
            name_entry.bind("<Return>", submit)
            key_entry.bind("<Return>", submit)
            esc2 = root.bind("<Escape>", lambda e: close2(), add="+")
            utils.modal_wait_begin(done2)      # V1.15.12：关窗时能放行
            try:
                slide_in(root, ov)
                name_entry.focus_set()
                name_entry.selection_range(0, "end")
                root.wait_variable(done2)
            except tk.TclError:
                pass
            finally:
                utils.modal_wait_end(done2)
            return out["res"]

        # ---------- 重命名：落盘 ----------
        def do_rename(old_key: str) -> None:
            res = ask_rename(old_key)
            if not res:
                return
            new_name, new_key = res
            if new_name == theme.label(old_key) and new_key == old_key:
                return
            old_path = theme.path_of(old_key)
            new_path = theme.path_of(new_key)
            try:
                with open(old_path, "r", encoding="utf-8-sig") as fh:
                    data = json.load(fh)
            except Exception as exc:
                self._show("重命名主题", f"无法读取主题文件：\n{old_path}\n{exc}",
                           kind="error")
                return
            if not isinstance(data, dict):
                self._show("重命名主题", f"主题文件内容不是 JSON 对象：\n{old_path}",
                           kind="error")
                return
            data["name"] = new_name
            try:
                with open(new_path, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
                if new_key != old_key and os.path.exists(old_path):
                    os.remove(old_path)
                if new_key != old_key:
                    # 按钮皮肤 zip 跟随改名（V1.15.13：与 json 同目录同名）
                    old_zip = theme.skin_path(old_key)
                    if os.path.exists(old_zip):
                        try:
                            os.replace(old_zip, theme.skin_path(new_key))
                        except OSError:
                            pass
            except Exception as exc:
                self._show("重命名主题", f"写入失败：\n{new_path}\n{exc}",
                           kind="error")
                return
            theme.scan()
            # 若改的正是当前生效/选中的主题 → 同步配置里的 key
            if getattr(app, "theme_name", None) == old_key:
                app.theme_name = new_key
                app._schedule_config_save()
                try:
                    app.op.set_theme_display(new_key)
                except Exception:
                    pass
            refresh(new_key)
            msg_var.set(f"已重命名：「{new_name}」（{new_key}.json）")

        # ---------- 删除（红色警告） ----------
        def do_delete(key: str) -> None:
            if key == theme.DEFAULT_THEME:
                return
            label = theme.label(key)
            path = theme.path_of(key)
            zip_path = theme.skin_path(key)
            extra = f"\n{zip_path}" if os.path.exists(zip_path) else ""
            ans = self._show(
                "删除主题",
                f"确定要删除主题「{label}」吗？\n\n"
                f"将删除文件：\n{path}{extra}\n\n此操作不可撤销！",
                kind="error",
                buttons=(("删除", "delete"), ("取消", "cancel")))
            if ans != "delete":
                return
            try:
                os.remove(path)
            except Exception as exc:
                self._show("删除主题", f"删除失败：\n{path}\n{exc}", kind="error")
                return
            # 同名按钮皮肤 zip 一并删除（V1.15.13）
            try:
                if os.path.exists(zip_path):
                    os.remove(zip_path)
            except OSError:
                pass
            theme.scan()
            if getattr(app, "theme_name", None) == key:
                app.theme_name = theme.DEFAULT_THEME
                app._schedule_config_save()
                try:
                    app.op.set_theme_display(theme.DEFAULT_THEME)
                except Exception:
                    pass
            refresh()
            msg_var.set(f"已删除主题「{label}」")

        # ---------- 导入（复用「打开」界面，只显示 .json） ----------
        def do_import() -> None:
            _folders, files = FileSelector(app).ask(
                exts={".json"}, title="导入主题",
                allow_folders=False,
                filetypes=[("主题 JSON", "*.json"), ("所有文件", "*.*")],
                system_title_files="选择主题 json 文件")
            app._dialog_open = True
            if not files:
                return

            tdir = theme.ensure_theme_dir()
            items = [(src, theme.inspect_file(src)) for src in files]
            # 导入固定放 theme 根目录（V1.15.10）：只与根目录同名 key 冲突
            taken = {k.lower() for k in theme.names() if "/" not in k}
            taken.add(theme.DEFAULT_THEME.lower())
            conflict_flags = [(not info["error"])
                              and info["key"].lower() in taken
                              for _src, info in items]

            rejected: list[tuple[str, str]] = []        # (文件名, 原因)
            incomplete: list[tuple[str, list[str]]] = []  # (显示名, 缺失字段)
            skipped: list[str] = []
            notes: list[str] = []
            imported: list[str] = []
            bulk: str | None = None
            cancelled = False

            for i, (src, info) in enumerate(items):
                base = os.path.basename(src)
                if info["error"]:
                    rejected.append((base, info["error"]))
                    continue
                key, name = info["key"], info["name"]
                action = "copy"
                is_builtin_conflict = key.lower() in {
                    theme.DEFAULT_THEME.lower()}
                if conflict_flags[i]:
                    if bulk is None and not is_builtin_conflict:
                        remaining = sum(1 for f in conflict_flags[i:] if f)
                        choice, checked = self._show_checked(
                            "主题文件同名",
                            f"主题文件「{base}」与已有主题同名：\n"
                            f"key = {key}（{name}）\n\n如何处理？",
                            kind="question",
                            buttons=(("覆盖", "overwrite"),
                                     ("改名保留", "rename"),
                                     ("跳过", "skip"),
                                     ("取消导入", "cancel")),
                            checkbox=f"为之后所有冲突应用（共 {remaining} 个）")
                        if choice == "cancel":
                            cancelled = True
                            break
                        if checked:
                            bulk = choice
                        action = choice
                    elif bulk is not None:
                        action = "rename" if (
                            bulk == "overwrite" and is_builtin_conflict
                        ) else bulk
                    else:
                        # 仅与内置主题 key 冲突（无法覆盖）→ 改名保留 + 备注
                        action = "rename"
                target_key = key
                if action == "skip":
                    skipped.append(base)
                    continue
                if action == "rename":
                    target_key = _unique_key(key, taken)
                dest = os.path.join(tdir, target_key + ".json")
                try:
                    shutil.copyfile(src, dest)
                except Exception as exc:
                    rejected.append((base, f"写入失败：{exc}"))
                    continue
                taken.add(target_key.lower())
                imported.append(target_key)
                if target_key != key:
                    notes.append(f"{base} → 已另存为 {target_key}.json")
                if info["missing"]:
                    incomplete.append((name, info["missing"]))

            theme.scan()
            if imported:
                refresh(imported[-1])
                msg_var.set(f"已导入 {len(imported)} 个主题")
            else:
                refresh()

            problems: list[str] = []
            if rejected:
                problems.append("未导入（不可用）：")
                for base, why in rejected:
                    problems.append(f"  · {base}：{why}")
            if incomplete:
                problems.append("已导入但不可用（字段缺失，选中可在预览侧查看）：")
                for nm, miss in incomplete:
                    problems.append(f"  · {nm}：缺 {len(miss)} 项")
            if skipped:
                problems.append("已跳过：")
                problems.extend(f"  · {b}" for b in skipped)
            if cancelled:
                problems.append("（已取消导入剩余文件）")
            problems.extend(notes)
            if problems:
                kind = "warning" if (rejected or incomplete) else "info"
                self._show("导入主题", "\n".join(problems), kind=kind)

        # ---------- 按钮 ----------
        edit_btn = SkinButton(act, text="编辑", command=lambda: on_edit(),
                              **btn_flat)
        edit_btn.pack(side="left")
        rename_btn = SkinButton(act, text="重命名", command=lambda: on_rename(),
                                **btn_flat)
        rename_btn.pack(side="left", padx=(px(8), 0))
        SkinButton(act, text="打开文件夹", command=app._open_theme_dir,
                   **btn_flat).pack(side="left", padx=(px(8), 0))
        del_btn = SkinButton(act, text="删除", command=lambda: on_delete(),
                             **btn_danger)
        del_btn.pack(side="left", padx=(px(8), 0))

        # 底部三按钮：导入 / 全部展开 / 全部折叠（等宽，V1.15.10）
        left_btns = tk.Frame(left, bg=self.BG_COLOR)
        left_btns.pack(fill="x", pady=(px(8), 0))
        for _col in range(3):
            left_btns.grid_columnconfigure(_col, weight=1,
                                           uniform="theme-left-btn")
        # width=9 让三个按钮的请求宽一致（CJK 一字算 2 unit），配合 uniform 等分；
        # 三按钮 padx 必须相同，否则「列宽相等但控件宽不等」（V1.15.10 实测）
        _btn_pad = px(3)
        SkinButton(left_btns, text="导入", command=do_import, width=9,
                   **btn_flat).grid(row=0, column=0, sticky="ew",
                                    padx=_btn_pad)
        SkinButton(left_btns, text="全部展开",
                   command=lambda: _set_all_open(True), width=9,
                   **btn_flat).grid(row=0, column=1, sticky="ew",
                                    padx=_btn_pad)
        SkinButton(left_btns, text="全部折叠",
                   command=lambda: _set_all_open(False), width=9,
                   **btn_flat).grid(row=0, column=2, sticky="ew",
                                   padx=_btn_pad)

        tk.Label(bar, textvariable=msg_var, bg=self.BG_COLOR, fg=self.TIP_FG,
                 font=app.button_font_sm, anchor="w").pack(side="left")

        def on_ok() -> None:
            key = state.get("key")
            if not key:
                return
            missing = theme.missing_fields(key)
            if missing:
                self._show(
                    "主题文件不完整",
                    f"主题「{theme.label(key)}」缺少或包含无效字段：\n"
                    + theme.format_fields(missing)
                    + f"\n\n请修正 {theme.path_of(key)}"
                    " 后重启播放器。",
                    kind="error")
                return
            _close(True)

        def on_rename() -> None:
            key = state.get("key")
            if not key or key == theme.DEFAULT_THEME:
                return
            do_rename(key)

        def on_delete() -> None:
            key = state.get("key")
            if not key or key == theme.DEFAULT_THEME:
                return
            do_delete(key)

        ok_btn = SkinButton(bar, text="确定", command=on_ok, **btn_primary)
        ok_btn.pack(side="right")
        cancel_btn = SkinButton(bar, text="取消", command=lambda: _close(False),
                                **btn_flat)
        cancel_btn.pack(side="right", padx=(0, px(8)))

        # ---------- 编辑模式（V1.15.11） ----------
        # 左侧主题树 → 编辑项列表（显示名 / 描述 / 21 个颜色字段；颜色行自带色块底色）；
        # 点颜色行弹系统取色器 → 右侧预览实时刷新；点「保存」才写 json，「取消」放弃。
        edit: dict = {"on": False, "key": "", "name": "", "desc": "",
                      "colors": {}, "tree": None, "btns": None}
        edit_nodes: dict[str, str] = {}      # iid → "name"/"description"/颜色字段

        def _contrast_fg(color: str) -> str:
            """色块上的文字用黑还是白（按亮度，保证可读）。"""
            try:
                r = int(color[1:3], 16)
                g = int(color[3:5], 16)
                b = int(color[5:7], 16)
            except (ValueError, IndexError):
                return self.FG_COLOR
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            return "#000000" if lum >= 140 else "#FFFFFF"

        def _ensure_edit_lb() -> ttk.Treeview:
            if edit["tree"] is None:
                # V1.15.12：多一列 val 专放色值（anchor="e" 右对齐）；
                # #0 列放中文字段名（stretch 吃掉剩余宽）→ 色值贴右缘
                ev = ttk.Treeview(left, columns=("val",), show="tree",
                                  style=_style, height=12,
                                  selectmode="browse")
                _val_w = max(app.list_font.measure("#RRGGBB") + px(16),
                             px(64))
                ev.column("#0",
                          width=max(_char_w * 20, _char_w * 36 - _val_w),
                          stretch=True)
                ev.column("val", width=_val_w, anchor="e", stretch=False)
                ev.bind("<Button-1>", on_edit_click)
                edit["tree"] = ev
            return edit["tree"]

        def _ensure_edit_btns() -> tk.Frame:
            if edit["btns"] is None:
                f = tk.Frame(left, bg=self.BG_COLOR)
                for _c in (0, 1):
                    f.grid_columnconfigure(_c, weight=1,
                                           uniform="theme-edit-btn")
                SkinButton(f, text="保存", command=on_edit_save, width=9,
                           **btn_primary).grid(row=0, column=0, sticky="ew",
                                               padx=px(3))
                SkinButton(f, text="取消", command=on_edit_cancel, width=9,
                           **btn_flat).grid(row=0, column=1, sticky="ew",
                                            padx=px(3))
                edit["btns"] = f
            return edit["btns"]

        def _edited_palette() -> dict[str, str]:
            """编辑中的调色板（未设置的字段用内置调色板兜底，保证预览能画）。"""
            pal: dict[str, str] = {}
            for f in theme.FIELDS:
                v = edit["colors"].get(f) or ""
                pal[f] = (v if theme.is_color(v)
                          else theme.BUILTIN_PALETTE.get(f, "#808080"))
            return pal

        def _show_edit_preview() -> None:
            for w in preview.winfo_children():
                w.destroy()
            build_swatch(preview, edit["key"], pal=_edited_palette(),
                         label=edit["name"] or "（未命名）", desc=edit["desc"])

        def _refresh_edit_rows() -> None:
            """重建左侧编辑项列表（V1.15.11）。

            行 = #0 列「中文字段名」+ val 列「色值（右对齐）」（V1.15.12）；
            颜色行用 tag 把整行染成该颜色；**不设选中** —— 选中态会被 style 的
            selected 颜色盖成强调色（V1.15.12 修：设色后该行不再变强调色）。
            """
            tv = edit["tree"]
            if tv is None:
                return
            old = tv.get_children()
            if old:
                tv.delete(*old)
            edit_nodes.clear()
            one_line = " ".join((edit["desc"] or "").split("\n"))
            tv.insert("", "end", iid="f::name",
                      text=f"显示名　{edit['name'] or '（空）'}", values=("",))
            edit_nodes["f::name"] = "name"
            tv.insert("", "end", iid="f::description",
                      text=f"描述　{one_line or '（空）'}", values=("",))
            edit_nodes["f::description"] = "description"
            tv.tag_configure("unset", background=self.SUBTLE_COLOR,
                             foreground=self.TIP_FG)
            for f in theme.FIELDS:
                iid = "f::" + f
                cname = FIELD_LABELS.get(f, f)
                edit_nodes[iid] = f
                val = edit["colors"].get(f) or ""
                if theme.is_color(val):
                    tv.insert("", "end", iid=iid, text=cname,
                              values=(val,), tags=(f,))
                    tv.tag_configure(f, background=val,
                                     foreground=_contrast_fg(val))
                else:
                    tv.insert("", "end", iid=iid, text=cname,
                              values=("未设置",), tags=("unset",))

        def _pick_color(field: str) -> None:
            """弹系统取色器选色（V1.15.11）并即时刷新列表与预览。"""
            cur = edit["colors"].get(field) or ""
            init = cur if theme.is_color(cur) else "#000000"
            try:
                _rgb, picked = colorchooser.askcolor(
                    color=init, parent=root,
                    title=f"选择颜色 - {FIELD_LABELS.get(field, field)}")
            except Exception:
                picked = None
            if not picked:
                return
            val = str(picked).strip().upper()
            if not theme.is_color(val):
                return
            edit["colors"][field] = val
            _refresh_edit_rows()
            _show_edit_preview()

        def _ask_text(title: str, initial: str,
                      multiline: bool = False) -> str | None:
            """单行/多行文本输入面板（V1.15.11；同「重命名」面板风格）。"""
            out: dict = {"res": None}
            done3 = tk.BooleanVar(master=root, value=False)
            self._depth += 1
            ov = tk.Frame(root, bg=self.BG_COLOR)
            ov.place(x=0, y=0, relwidth=1, relheight=1)
            ov.lift()
            panel = tk.Frame(ov, bg=self.SUBTLE_COLOR, padx=px(20), pady=px(16),
                             highlightthickness=2,
                             highlightbackground=self.ACCENT_COLOR)
            panel.place(relx=0.5, rely=0.5, anchor="center")
            tk.Label(panel, text=title, bg=self.SUBTLE_COLOR,
                     fg=self.ACCENT_COLOR, font=app.title_font,
                     anchor="w").pack(fill="x")
            var = tk.StringVar(value="")
            if multiline:
                widget = tk.Text(panel, width=44, height=5, wrap="word",
                                 bg=self.ENTRY_BG, fg=self.FG_COLOR,
                                 insertbackground=self.FG_COLOR, relief="flat",
                                 font=app.info_font, highlightthickness=1,
                                 highlightbackground=self.SUBTLE_COLOR,
                                 highlightcolor=self.ACCENT_COLOR)
                widget.pack(fill="both", expand=True, pady=(px(10), 0))
                widget.insert("1.0", initial)
            else:
                var.set(initial)
                widget = tk.Entry(panel, textvariable=var, bg=self.ENTRY_BG,
                                  fg=self.FG_COLOR,
                                  insertbackground=self.FG_COLOR, relief="flat",
                                  font=app.info_font, highlightthickness=1,
                                  highlightbackground=self.SUBTLE_COLOR,
                                  highlightcolor=self.ACCENT_COLOR)
                widget.pack(fill="x", pady=(px(10), 0), ipady=px(3),
                            ipadx=px(4))
            tk.Label(panel,
                     text=("（可多行，支持 \\n 换行）" if multiline
                           else "（显示名，不能为空）"),
                     bg=self.SUBTLE_COLOR, fg=self.TIP_FG,
                     font=app.button_font_sm, anchor="w").pack(
                fill="x", pady=(px(4), 0))
            err_var = tk.StringVar(value="")
            tk.Label(panel, textvariable=err_var, bg=self.SUBTLE_COLOR,
                     fg=self.DANGER_FG, font=app.button_font_sm,
                     anchor="w").pack(fill="x", pady=(px(6), 0))
            btns = tk.Frame(panel, bg=self.SUBTLE_COLOR)
            btns.pack(fill="x", pady=(px(10), 0))
            closing3 = {"on": False}

            def close3() -> None:
                if closing3["on"]:
                    return
                closing3["on"] = True
                try:
                    root.unbind("<Escape>", esc3)
                except Exception:
                    pass

                def _after_close3() -> None:
                    try:
                        ov.destroy()
                    except tk.TclError:
                        pass
                    self._depth = max(0, self._depth - 1)
                    try:
                        done3.set(True)
                    except tk.TclError:
                        pass

                slide_out(root, ov, on_done=_after_close3)

            def submit(_event=None) -> str:
                text = (widget.get("1.0", "end-1c") if multiline
                        else var.get()).strip()
                if not multiline and not text:
                    err_var.set("显示名不能为空")
                    return "break"
                out["res"] = text
                close3()
                return "break"

            SkinButton(btns, text="确定", command=submit,
                       **btn_primary).pack(side="right")
            SkinButton(btns, text="取消", command=close3,
                       **btn_flat).pack(side="right", padx=(0, px(8)))
            if not multiline:
                widget.bind("<Return>", submit)
            esc3 = root.bind("<Escape>", lambda e: close3(), add="+")
            utils.modal_wait_begin(done3)      # V1.15.12：关窗时能放行
            try:
                slide_in(root, ov)
                widget.focus_set()
                root.wait_variable(done3)
            except tk.TclError:
                pass
            finally:
                utils.modal_wait_end(done3)
            return out["res"]

        def _edit_name() -> None:
            res = _ask_text("编辑显示名", edit["name"])
            if res is None:
                return
            edit["name"] = res
            _refresh_edit_rows()
            _show_edit_preview()

        def _edit_desc() -> None:
            res = _ask_text("编辑描述（可多行）", edit["desc"], multiline=True)
            if res is None:
                return
            edit["desc"] = res
            _refresh_edit_rows()
            _show_edit_preview()

        def on_edit_click(event: tk.Event) -> str | None:
            """单击编辑项 → 选色 / 改显示名 / 改描述（V1.15.11）。"""
            tv = edit["tree"]
            if tv is None:
                return None
            try:
                iid = tv.identify_row(event.y)
            except tk.TclError:
                return None
            field = edit_nodes.get(iid or "")
            if not field:
                return None
            if field == "name":
                _edit_name()
            elif field == "description":
                _edit_desc()
            else:
                _pick_color(field)
            return "break"

        def _set_edit_buttons(on: bool) -> None:
            st = "disabled" if on else "normal"
            for b in (edit_btn, rename_btn, del_btn, ok_btn, cancel_btn):
                try:
                    b.config(state=st)
                except tk.TclError:
                    pass

        def on_edit() -> None:
            """进入编辑模式（V1.15.11）：左侧树 → 编辑项列表。"""
            key = state.get("key")
            if not key or key == theme.DEFAULT_THEME or edit["on"]:
                return
            path = theme.path_of(key)
            try:
                with open(path, "r", encoding="utf-8-sig") as fh:
                    data = json.load(fh)
                if not isinstance(data, dict):
                    raise ValueError("内容不是 JSON 对象")
            except Exception as exc:
                self._show("编辑主题", f"无法读取主题文件：\n{path}\n{exc}",
                           kind="error")
                return
            desc = data.get("description")
            edit["key"] = key
            edit["name"] = str(data.get("name") or "").strip()
            edit["desc"] = desc.strip() if isinstance(desc, str) else ""
            edit["colors"] = {
                f: (str(data.get(f)).upper()
                    if theme.is_color(data.get(f)) else "")
                for f in theme.FIELDS}
            edit["on"] = True
            lb.pack_forget()
            left_btns.pack_forget()
            _ensure_edit_lb().pack(side="top", fill="both", expand=True)
            _ensure_edit_btns().pack(fill="x", pady=(px(8), 0))
            _refresh_edit_rows()
            _show_edit_preview()
            _set_edit_buttons(True)
            msg_var.set(f"正在编辑「{edit['name'] or key}」：点击字段修改"
                        "（显示名 / 描述 / 颜色），改完点「保存」")

        def _leave_edit_ui() -> None:
            """退出编辑模式的 UI 切换（不写盘、不刷新预览）。"""
            if edit["tree"] is not None:
                edit["tree"].pack_forget()
            if edit["btns"] is not None:
                edit["btns"].pack_forget()
            lb.pack(side="top", fill="both", expand=True)
            left_btns.pack(fill="x", pady=(px(8), 0))
            edit["on"] = False
            _set_edit_buttons(False)

        def on_edit_cancel() -> None:
            """取消编辑（丢弃改动，V1.15.11）。"""
            if not edit["on"]:
                return
            key = edit["key"]
            _leave_edit_ui()
            refresh(key)
            msg_var.set("已取消编辑（未保存）")

        def on_edit_save() -> None:
            """保存编辑（V1.15.11）：校验 → 写回 json → scan → 退出编辑。"""
            if not edit["on"]:
                return
            key = edit["key"]
            name = edit["name"].strip()
            if not name:
                self._show("保存主题", "显示名不能为空。", kind="warning")
                return
            missing = [f for f in theme.FIELDS
                       if not theme.is_color(edit["colors"].get(f) or "")]
            if missing:
                self._show("保存主题",
                           "还有字段未设置：\n" + theme.format_fields(missing),
                           kind="error")
                return
            path = theme.path_of(key)
            data: dict = {}
            try:
                with open(path, "r", encoding="utf-8-sig") as fh:
                    old = json.load(fh)
                if isinstance(old, dict):
                    data = old               # 保留未知字段（如有）
            except Exception:
                data = {}
            data["name"] = name
            desc = edit["desc"].strip()
            if desc:
                data["description"] = desc
            else:
                data.pop("description", None)
            for f in theme.FIELDS:
                data[f] = str(edit["colors"][f]).upper()
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
            except Exception as exc:
                self._show("保存主题", f"写入失败：\n{path}\n{exc}",
                           kind="error")
                return
            theme.scan()
            _leave_edit_ui()
            refresh(key)
            if getattr(app, "theme_name", None) == key:
                try:
                    app.op.set_theme_display(key)
                except Exception:
                    pass
            msg_var.set(f"已保存主题「{name}」（配色改动重启后生效）")

        # ---------- 模态 ----------
        def on_escape(_event=None):
            if self._depth > 0:
                return None
            if edit["on"]:
                on_edit_cancel()
                return "break"
            _close(False)
            return "break"

        esc_bind = root.bind("<Escape>", on_escape, add="+")

        slide_in(root, overlay)      # 进场动画：由下向上滑入 + 控件渐显（V1.15.7）
        refresh()
        utils.modal_wait_begin(done)      # V1.15.12：关窗时能放行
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

        return result["key"]
