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
from tkinter import ttk
from typing import TYPE_CHECKING

import theme
from select_file import FileSelector
from utils import slide_in, slide_out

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

        lb = tk.Listbox(
            left, bg=self.BG_COLOR, fg=self.FG_COLOR, font=app.list_font,
            width=18, height=12,
            selectbackground=self.ACCENT_COLOR, selectforeground=self.BG_COLOR,
            highlightthickness=0, relief="flat", activestyle="none",
            exportselection=False)
        lb.pack(side="top", fill="both", expand=True)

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

        def _add_description(box: tk.Frame, key: str, fg: str) -> None:
            """在预览框内部左下角显示主题描述（无描述 → 不显示也不占位）。"""
            desc = theme.description(key)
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
            _add_description(box, key, self.TIP_FG)
            tk.Label(box, text=f"主题「{theme.label(key)}」不可用",
                     bg=self.BG_COLOR, fg=self.DANGER_FG,
                     font=app.title_font, anchor="w").pack(fill="x")
            tk.Label(box, text="缺少或包含无效字段：", bg=self.BG_COLOR,
                     fg=self.DANGER_FG, font=app.info_font,
                     anchor="w").pack(fill="x", pady=(px(8), 0))
            tk.Label(box, text=theme.format_fields(missing), bg=self.BG_COLOR,
                     fg=self.DANGER_FG, font=app.info_font,
                     justify="left", anchor="nw").pack(fill="x", pady=(px(4), 0))
            path = os.path.join(theme.theme_dir(), key + ".json")
            tk.Label(box, text="文件：" + path, bg=self.BG_COLOR, fg=self.TIP_FG,
                     font=app.button_font_sm, anchor="w", justify="left",
                     wraplength=px(460)).pack(fill="x", pady=(px(12), 0))

        # ---------- 预览：示例控件 + 弹窗色块 ----------
        def build_swatch(pv: tk.Frame, key: str) -> None:
            pal = theme.PALETTES[key]
            pv.configure(bg=pal["bg"], highlightbackground=pal["subtle"])
            box = tk.Frame(pv, bg=pal["bg"], padx=px(14), pady=px(12))
            box.pack(fill="both", expand=True)
            _add_description(box, key, pal["translation"])   # 左下角描述（V1.15.9）

            tk.Label(box, text=f"示例界面 · {theme.label(key)}", bg=pal["bg"],
                     fg=pal["translation"], font=app.button_font_sm,
                     anchor="w").pack(fill="x")

            row = tk.Frame(box, bg=pal["bg"])
            row.pack(fill="x", pady=(px(6), 0))
            tk.Label(row, text="歌词 / 正文文字", bg=pal["bg"], fg=pal["fg"],
                     font=app.title_font, anchor="w").pack(side="left")
            tk.Label(row, text="按钮", bg=pal["accent"], fg=pal["bg"],
                     font=app.button_font_sm, padx=px(10),
                     pady=px(2)).pack(side="right")
            tk.Label(row, text="重置", bg=pal["accent_dark"], fg=pal["fg"],
                     font=app.button_font_sm, padx=px(10),
                     pady=px(2)).pack(side="right", padx=(0, px(6)))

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
            tk.Label(brow, text="置灰按钮", bg=pal["subtle"], fg=pal["disabled_fg"],
                     font=app.button_font_sm, padx=px(10),
                     pady=px(2)).pack(side="left")
            tk.Label(brow, text="成功", bg=pal["success_bg"], fg=pal["success_fg"],
                     font=app.button_font_sm, padx=px(10),
                     pady=px(2)).pack(side="left", padx=(px(6), 0))
            tk.Label(brow, text="危险", bg=pal["danger_bg"], fg=pal["danger_fg"],
                     font=app.button_font_sm, padx=px(10),
                     pady=px(2)).pack(side="left", padx=(px(6), 0))
            tk.Label(brow, text="底部信息", bg=pal["bg"], fg=pal["footer_fg"],
                     font=app.button_font_sm).pack(side="right")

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

        def refresh(select_key: str | None = None) -> None:
            keys = theme.names()
            lb.delete(0, "end")
            for k in keys:
                suffix = "" if theme.is_complete(k) else "（不可用）"
                lb.insert("end", theme.label(k) + suffix)
            target = select_key or state.get("key") or getattr(app, "theme_name", None)
            if target not in keys:
                target = keys[0] if keys else None
            if target is not None:
                idx = keys.index(target)
                lb.selection_clear(0, "end")
                lb.selection_set(idx)
                lb.activate(idx)
                lb.see(idx)
                state["key"] = target
            else:
                state["key"] = None
            show_selected()

        def on_select(_event: tk.Event | None = None) -> None:
            sel = lb.curselection()
            if not sel:
                return
            keys = theme.names()
            i = sel[0]
            if 0 <= i < len(keys):
                state["key"] = keys[i]
                show_selected()

        lb.bind("<<ListboxSelect>>", on_select)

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
            key_entry, key_var = _row("文件名", old_key)
            tk.Label(panel, text="（文件名即主题 key，不含 .json）",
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
                new_key = key_var.get().strip()
                if not new_name:
                    err_var.set("显示名不能为空")
                    return "break"
                if not new_key:
                    err_var.set("文件名不能为空")
                    return "break"
                if any(ch in _BAD_NAME_CHARS for ch in new_key) \
                        or new_key in (".", ".."):
                    err_var.set('文件名不能含 \\ / : * ? " < > |')
                    return "break"
                if new_key.lower() == theme.DEFAULT_THEME.lower() \
                        and old_key.lower() != theme.DEFAULT_THEME.lower():
                    err_var.set("文件名与内置主题 key 冲突")
                    return "break"
                if new_key != old_key and (
                        new_key in theme.LABELS
                        or os.path.exists(os.path.join(theme.theme_dir(),
                                                       new_key + ".json"))):
                    err_var.set("已存在同名主题或文件，请换一个文件名")
                    return "break"
                out["res"] = (new_name, new_key)
                close2()
                return "break"

            tk.Button(btns, text="确定", command=submit,
                      **btn_primary).pack(side="right")
            tk.Button(btns, text="取消", command=close2,
                      **btn_flat).pack(side="right", padx=(0, px(8)))
            name_entry.bind("<Return>", submit)
            key_entry.bind("<Return>", submit)
            esc2 = root.bind("<Escape>", lambda e: close2(), add="+")
            try:
                slide_in(root, ov)
                name_entry.focus_set()
                name_entry.selection_range(0, "end")
                root.wait_variable(done2)
            except tk.TclError:
                pass
            return out["res"]

        # ---------- 重命名：落盘 ----------
        def do_rename(old_key: str) -> None:
            res = ask_rename(old_key)
            if not res:
                return
            new_name, new_key = res
            if new_name == theme.label(old_key) and new_key == old_key:
                return
            tdir = theme.ensure_theme_dir()
            old_path = os.path.join(tdir, old_key + ".json")
            new_path = os.path.join(tdir, new_key + ".json")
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
            path = os.path.join(theme.ensure_theme_dir(), key + ".json")
            ans = self._show(
                "删除主题",
                f"确定要删除主题「{label}」吗？\n\n"
                f"将删除文件：\n{path}\n\n此操作不可撤销！",
                kind="error",
                buttons=(("删除", "delete"), ("取消", "cancel")))
            if ans != "delete":
                return
            try:
                os.remove(path)
            except Exception as exc:
                self._show("删除主题", f"删除失败：\n{path}\n{exc}", kind="error")
                return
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
            taken = {n[:-5].lower() for n in os.listdir(tdir)
                     if n.lower().endswith(".json")}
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
        rename_btn = tk.Button(act, text="重命名", command=lambda: on_rename(),
                               **btn_flat)
        rename_btn.pack(side="left")
        tk.Button(act, text="打开文件夹", command=app._open_theme_dir,
                  **btn_flat).pack(side="left", padx=(px(8), 0))
        del_btn = tk.Button(act, text="删除", command=lambda: on_delete(),
                            **btn_danger)
        del_btn.pack(side="left", padx=(px(8), 0))

        tk.Button(left, text="导入", command=do_import,
                  **btn_flat).pack(fill="x", pady=(px(8), 0))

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
                    + f"\n\n请修正 {os.path.join(theme.theme_dir(), key + '.json')}"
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

        tk.Button(bar, text="确定", command=on_ok,
                  **btn_primary).pack(side="right")
        tk.Button(bar, text="取消", command=lambda: _close(False),
                  **btn_flat).pack(side="right", padx=(0, px(8)))

        # ---------- 模态 ----------
        def on_escape(_event=None):
            if self._depth > 0:
                return None
            _close(False)
            return "break"

        esc_bind = root.bind("<Escape>", on_escape, add="+")

        slide_in(root, overlay)      # 进场动画：由下向上滑入 + 控件渐显（V1.15.7）
        refresh()
        try:
            lb.focus_set()
            root.wait_variable(done)
        except tk.TclError:
            pass
        finally:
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
