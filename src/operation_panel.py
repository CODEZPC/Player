"""右侧操作区面板（V1.7.7 从 app.py 提取）—— 倍速 / 音高 / 音量 / 高级功能 / 选项 / 歌词选项。

- 深色平滑滚动容器 `SmoothScrollFrame`（改造自 note/scrolling-example.py）：
  鼠标滚轮（滑块上也生效）平滑滚动；**内容不超一屏时滚动条自动隐藏**，
  后续添加更多设置项不会改变窗口宽度/高度。
- 拖动交互内聚于此：倍速「左取消(红)/右重置(蓝)」、音高与高级功能的蓝色「重置」条。
- 控件以公开属性暴露（`speed_var` / `vol_var` / `mode_btns` ...），
  app 与控制台经 `app.op` 访问（如 `app.op.vol_var`、`app.op.update_vol_preview()`）。
"""

import tkinter as tk
from tkinter import ttk

import theme
import utils
from btn_skin import SkinButton

# 「自定义」锚点九宫格按钮文本（3 行 × 3 列，行内/行间无缝）
LYRIC_ANCHOR_SYMBOLS = {"tl": "↖", "t": "↑", "tr": "↗",
                        "l": "←", "c": "·", "r": "→",
                        "bl": "↙", "b": "↓", "br": "↘"}


class SmoothScrollFrame(tk.Frame):
    """深色平滑滚动容器：把内容放进 `self.inner` 即可。

    与示例的差异：滚动条超出才显示（自动隐藏）、滑块上也响应滚轮、
    动画带销毁防护、`<Configure>` 时自动为新增子控件补绑滚轮。
    """

    PIXELS_PER_NOTCH = 70    # 鼠标滚轮一格滚动像素
    EASING = 0.22            # 缓动系数 0~1，越大越快越"硬"
    FRAME_MS = 16            # 帧间隔 ≈ 60fps
    SNAP = 0.5               # 差值小于此值直接吸附，避免无限逼近
    WHEEL_SKIP = {"Text", "Listbox"}   # 这些控件上滚轮交给控件自身

    def __init__(self, master, bg: str | None = None,
                 scrollbar_style: str | None = None, **kwargs) -> None:
        bg = bg or theme.BG_COLOR          # 默认取当前主题底色（V1.15.3）
        super().__init__(master, bg=bg, **kwargs)
        self._bg = bg

        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0,
                                takefocus=0, bg=bg)
        sb_cfg: dict = {"orient": "vertical", "command": self._on_scrollbar}
        if scrollbar_style:
            sb_cfg["style"] = scrollbar_style
        self.vbar = ttk.Scrollbar(self, **sb_cfg)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw")

        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self._target = 0.0       # 目标偏移（像素）
        self._anim_id = None
        self._wheel_bound: set = set()
        self._vbar_shown = False

    # ---------------- 布局 ----------------
    def _on_inner_configure(self, event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_vbar_visibility()
        self.bind_wheel()   # 动态新增的子控件自动补绑滚轮

    def _on_canvas_configure(self, event) -> None:
        self.canvas.itemconfigure(self._win, width=event.width)
        self._update_vbar_visibility()

    def _update_vbar_visibility(self) -> None:
        """内容超出视口才显示滚动条（不占宽）。"""
        try:
            need = self._content_height() > self.canvas.winfo_height() + 1
        except tk.TclError:
            return
        if need and not self._vbar_shown:
            self.vbar.pack(side="right", fill="y")
            self._vbar_shown = True
        elif not need and self._vbar_shown:
            self.vbar.pack_forget()
            self._vbar_shown = False

    # ---------------- 几何辅助 ----------------
    def _content_box(self):
        return self.canvas.bbox("all")

    def _content_height(self) -> int:
        box = self._content_box()
        return (box[3] - box[1]) if box else 0

    def _max_offset(self) -> float:
        return max(0.0, self._content_height() - self.canvas.winfo_height())

    def _current_offset(self) -> float:
        box = self._content_box()
        y0 = box[1] if box else 0
        return self.canvas.canvasy(0) - y0

    def _apply(self, offset: float) -> None:
        h = self._content_height()
        if h > 0:
            self.canvas.yview_moveto(offset / h)

    # ---------------- 滚动条：即时响应，不做动画 ----------------
    def _on_scrollbar(self, *args) -> None:
        self._cancel_anim()
        self.canvas.yview(*args)
        self._target = self._current_offset()

    # ---------------- 对外接口 ----------------
    def scroll_by(self, px: float) -> None:
        """px > 0：内容上移（看更下方的内容）。"""
        self._target = max(0.0, min(self._max_offset(), self._target + px))
        self._start_anim()

    def scroll_to(self, px: float, animate: bool = True) -> None:
        self._target = max(0.0, min(self._max_offset(), float(px)))
        if animate:
            self._start_anim()
        else:
            self._cancel_anim()
            self._apply(self._target)

    def scroll_to_widget(self, widget, margin: int = 24,
                         animate: bool = True) -> None:
        """把某个控件滚进可见区域（配合聚焦/高亮使用）。"""
        self.update_idletasks()
        top = widget.winfo_rooty() - self.inner.winfo_rooty()
        bottom = top + widget.winfo_height()
        view_h = self.canvas.winfo_height()
        cur = self._current_offset()
        if top - margin < cur:
            self.scroll_to(top - margin, animate)
        elif bottom + margin > cur + view_h:
            self.scroll_to(bottom + margin - view_h, animate)

    # ---------------- 缓动动画 ----------------
    def _start_anim(self) -> None:
        # 「动画」档位为「关闭」时不做平滑：直接到目标位置（V1.15.8）
        if not utils.anim_smooth_enabled():
            self._cancel_anim()
            self._apply(self._target)
            return
        if self._anim_id is None:
            self._anim_id = self.after(self.FRAME_MS, self._animate)

    def _cancel_anim(self) -> None:
        if self._anim_id is not None:
            try:
                self.after_cancel(self._anim_id)
            except tk.TclError:
                pass
            self._anim_id = None

    def _animate(self) -> None:
        self._anim_id = None
        try:
            if not self.winfo_exists():
                return
            # 窗口尺寸可能已变化：目标值随之钳制
            self._target = max(0.0, min(self._max_offset(), self._target))
            current = self._current_offset()
            diff = self._target - current
            if abs(diff) < self.SNAP:
                self._apply(self._target)      # 吸附到精确位置
                return
            self._apply(current + diff * self.EASING)
            self._anim_id = self.after(self.FRAME_MS, self._animate)
        except tk.TclError:
            self._anim_id = None

    # ---------------- 滚轮 ----------------
    def bind_wheel(self, *widgets) -> None:
        """为控件（默认 canvas/滚动条/inner 递归）绑定滚轮（幂等）。"""
        for w in (widgets or (self.inner, self.canvas, self.vbar)):
            self._bind_one(w)

    def _bind_one(self, widget) -> None:
        try:
            cls = widget.winfo_class()
        except tk.TclError:
            return
        if cls not in self.WHEEL_SKIP and widget not in self._wheel_bound:
            self._wheel_bound.add(widget)
            widget.bind("<MouseWheel>", self._on_wheel, add="+")   # Win/macOS
            widget.bind("<Button-4>", self._on_wheel, add="+")     # Linux 上滚
            widget.bind("<Button-5>", self._on_wheel, add="+")     # Linux 下滚
            # Tk 9（本机 9.0.4）：高精度触控板滚动只产生 <TouchpadScroll>，
            # 不产生 <MouseWheel>，必须单独绑定（V1.12.1）
            widget.bind("<TouchpadScroll>", self._on_touchpad_scroll, add="+")
        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for c in children:
            self._bind_one(c)

    def _on_wheel(self, event) -> None:
        if event.num == 4:                       # Linux 上滚
            px = -self.PIXELS_PER_NOTCH
        elif event.num == 5:                     # Linux 下滚
            px = self.PIXELS_PER_NOTCH
        elif abs(event.delta) >= 120:            # Windows：±120 的倍数
            px = -event.delta / 120.0 * self.PIXELS_PER_NOTCH
        else:                                    # macOS：像素级 delta
            px = -event.delta * 3.0
        self.scroll_by(px)

    def _on_touchpad_scroll(self, event) -> None:
        """Tk 9 高精度触控板滚动（V1.12.1；V1.12.2 修正方向）。

        Tk 9 的 `<TouchpadScroll>` 在 Windows/macOS 上把触控板双指滚动映射
        为单一事件，`%D`（即 `event.delta`）是**打包整数**：
        **X 增量在高 16 位、Y 增量在低 16 位**，各自为有符号 16 位数。
        旧实现直接把它当垂直位移——水平划产生的巨大高位值被全程当纵向距，
        表现为「上下划几乎无反应、左右划才滚动且方向错」。
        现只取 **Y（垂直）分量**并忽略水平分量。
        """
        dx, dy = self._split_touchpad_delta(event)
        if dy == 0:
            return          # 纯水平滑动：不滚动操作栏
        px = -dy * 3        # 与 MouseWheel 同号语义（正=向上滚），放大 3 倍更跟手
        if abs(px) < 4:
            px = 4 if px > 0 else -4   # 极小增量也保证有反馈
        self.scroll_by(px)

    @staticmethod
    def _split_touchpad_delta(event) -> tuple[int, int]:
        """拆分 TouchpadScroll 的打包 delta → (dx, dy)（V1.12.2）。

        优先调用 Tk 9 自带工具过程 `tk::PreciseScrollDeltas`（与官方语义
        完全一致），失败时本地按高/低 16 位有符号解包。
        """
        raw = getattr(event, "delta", 0) or 0
        widget = getattr(event, "widget", None)
        try:
            interp = widget.tk if widget is not None else None
            if interp is not None:
                vals = interp.splitlist(
                    interp.call("tk::PreciseScrollDeltas", str(raw)))
                if len(vals) == 2:
                    return int(vals[0]), int(vals[1])
        except Exception:
            pass
        try:
            packed = int(raw) & 0xFFFFFFFF
        except (TypeError, ValueError):
            return 0, 0
        dx = packed >> 16
        dy = packed & 0xFFFF
        if dx >= 0x8000:
            dx -= 0x10000
        if dy >= 0x8000:
            dy -= 0x10000
        return dx, dy

    def forget(self, widget) -> None:
        """销毁控件前调用，清理滚轮引用避免内存泄漏。"""
        self._wheel_bound.discard(widget)
        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for c in children:
            self.forget(c)


class OperationPanel:
    """右侧操作区：倍速 / 音高 / 音量 / 高级功能 / 选项区（自包含）。

    `app.op` 即本对象；控件均为公开属性，供 app / 控制台读写。
    """

    def __init__(self, app, parent: tk.Frame) -> None:
        # 延迟导入：app 在本模块导入时尚未定义这些常量
        from app import (ACCENT_COLOR, ACCENT_DARK, BG_COLOR, DANGER_BG,
                         DANGER_FG, DIALOG_WARNING_FG, DISABLED_FG, FG_COLOR,
                         FOOTER_FG, SUBTLE_COLOR, SUCCESS_BG, SUCCESS_FG)
        self.app = app
        self.BG_COLOR = BG_COLOR
        self.FG_COLOR = FG_COLOR
        self.ACCENT_COLOR = ACCENT_COLOR
        self.SUBTLE_COLOR = SUBTLE_COLOR
        self.ACCENT_DARK = ACCENT_DARK
        self.DANGER_BG = DANGER_BG
        self.DANGER_FG = DANGER_FG
        self.WARN_FG = DIALOG_WARNING_FG
        self.DISABLED_FG = DISABLED_FG
        self.SUCCESS_BG = SUCCESS_BG
        self.SUCCESS_FG = SUCCESS_FG

        # 拖动状态
        self._speed_dragging = False
        self._pitch_dragging = False
        self._adv_dragging = False
        self._adv_active: str | None = None
        self._lyric_opt_active: str | None = None
        self._dragging_key: str | None = None   # 正在拖动的滑块 key（V1.13.6）

        # 选项区按钮组
        self.lyric_mode_btns: dict[str, tk.Button] = {}
        self.lyric_anchor_btns: dict[str, tk.Button] = {}
        self.mode_btns: dict[str, tk.Button] = {}
        self.topmost_btns: dict[bool, tk.Button] = {}
        self.global_btns: dict[bool, tk.Button] = {}   # 全局模式（V1.12.0）
        self.ipc_btns: dict[bool, tk.Button] = {}      # IPC 服务开关（V1.13.4；V1.14.0 移到「其他」）
        self.pitch_fix_btns: dict[bool, tk.Button] = {}   # 保音高（V1.14.0）
        self.exp_btns: dict[bool, tk.Button] = {}      # 实验性功能（V1.14.0）
        self.trans_btns: dict[bool, tk.Button] = {}    # 歌词自动翻译（V1.14.0）
        self.subtitle_btns: dict[bool, tk.Button] = {}  # 自动字幕（V1.14.0，锁定）
        self.dev_btns: dict[bool, tk.Button] = {}      # 开发者选项（V1.14.0）
        self.anim_btns: dict[str, tk.Button] = {}      # 动画档位（V1.15.8）
        self.btn_skin_btns: dict[bool, tk.Button] = {}  # 按钮皮肤开关（V1.15.15）
        self.FOOTER_FG = FOOTER_FG                    # 底部信息灰色（V1.12.0；V1.15.3 随主题）
        self._footer_hours = -1

        # 「歌词选项」行引用（模式变化时控制显隐/重排）
        self._lyric_mode_row: tk.Frame | None = None
        self.lyric_anchor_row: tk.Frame | None = None
        # 「其他」区子行引用（V1.14.0：按开关状态控制显隐）
        self._other_exp_row: tk.Frame | None = None
        self._other_dev_row: tk.Frame | None = None
        self._other_trans_row: tk.Frame | None = None
        self._other_engine_row: tk.Frame | None = None
        self._other_parallel_row: tk.Frame | None = None
        self._other_subtitle_row: tk.Frame | None = None
        self._other_ipc_row: tk.Frame | None = None
        self._other_console_row: tk.Frame | None = None

        # 滚动容器（内容不超一屏时滚动条自动隐藏）
        self.scroller = SmoothScrollFrame(
            parent, bg=BG_COLOR,
            scrollbar_style="LRC.Vertical.TScrollbar")
        self.scroller.pack(fill="both", expand=True)
        inner = self.scroller.inner

        self._build_speed(inner)
        self._build_pitch(inner)
        self._build_volume(inner)
        self._build_advanced(inner)
        self._build_options(inner)
        self._build_lyric_options(inner)
        self._build_appearance(inner)      # 外观：主题 + 动画（V1.15.8）
        self._build_other(inner)           # 其他：实验性/开发者（V1.14.0）
        self._build_footer(inner)          # 底部版本/陪伴时长（V1.12.0）
        self._build_reset_app(inner)       # 重置应用（面板最下方居中，V1.14.0）
        self.scroller.bind_wheel()

    # ---------------- 便捷引用 ----------------
    def _px(self, v: int, min_px: int = 0) -> int:
        return self.app._px(v, min_px)

    # ==================================================================
    # 构建：倍速 / 音高 / 音量 / 高级功能 / 选项区
    # ==================================================================

    def _build_speed(self, parent: tk.Frame) -> None:
        """倍速区：标题行兼作拖拽区（左取消红 / 右重置蓝）+ 滑块与数值。"""
        speed_frame = tk.Frame(parent, bg=self.BG_COLOR)
        speed_frame.pack(side="top", fill="x", pady=(4, 18))

        self.speed_cancel_row = tk.Frame(speed_frame, bg=self.BG_COLOR)
        self.speed_cancel_row.pack(fill="x")
        tk.Label(self.speed_cancel_row, text="倍速", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font).pack(side="left")

        slider_row = tk.Frame(speed_frame, bg=self.BG_COLOR)
        slider_row.pack(fill="x", pady=(2, 0))
        self.speed_var = tk.DoubleVar(value=1.0)
        self.speed_scale = ttk.Scale(
            slider_row, style="LRC.Horizontal.TScale", orient="horizontal",
            from_=0.1, to=3.0, variable=self.speed_var,
            command=self._on_speed_changed)
        self.speed_scale.pack(side="left", fill="x", expand=True)
        self.speed_scale.bind("<ButtonPress-1>", self._on_speed_press)
        self.speed_scale.bind("<ButtonRelease-1>", self._on_speed_release)
        self.speed_preview = tk.Label(
            slider_row, text="1.00x", width=6, bg=self.BG_COLOR,
            fg=self.FG_COLOR, font=self.app.info_font, anchor="e")
        self.speed_preview.pack(side="right", padx=(10, 0))

        # 保音高：关 / 开（V1.14.0：从标题行移出，独立一行置于倍速条下方）
        # V1.15.15：所有开/关统一「关 开」（开在右边）
        box = self._build_option_row(speed_frame, "保音高")
        for text, val in (("关", False), ("开", True)):
            self.pitch_fix_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self._set_pitch_fix(v))
        self.refresh_pitch_fix_buttons()

        # 拖拽条（拖动时覆盖标题行）：左半取消（红）/ 右半重置（蓝）
        self.speed_drag_bar = tk.Frame(speed_frame, height=self._px(36))
        self.speed_cancel_part = tk.Frame(self.speed_drag_bar,
                                          bg=self.DANGER_BG)
        self.speed_cancel_part.pack(side="left", fill="both", expand=True)
        tk.Label(self.speed_cancel_part, text="取消",
                 bg=self.DANGER_BG, fg=self.DANGER_FG,
                 font=self.app.button_font_sm).pack(expand=True)
        self.speed_reset_part = tk.Frame(self.speed_drag_bar,
                                         bg=self.ACCENT_DARK)
        self.speed_reset_part.pack(side="right", fill="both", expand=True)
        tk.Label(self.speed_reset_part, text="重置",
                 bg=self.ACCENT_DARK, fg=self.ACCENT_COLOR,
                 font=self.app.button_font_sm).pack(expand=True)

    def _build_pitch(self, parent: tk.Frame) -> None:
        """音高区（移调 ±12 半音，变调不变速）：标题行为重置条覆盖区。"""
        pitch_frame = tk.Frame(parent, bg=self.BG_COLOR)
        pitch_frame.pack(side="top", fill="x", pady=(0, 18))

        self.pitch_cancel_row = tk.Frame(pitch_frame, bg=self.BG_COLOR)
        self.pitch_cancel_row.pack(fill="x")
        tk.Label(self.pitch_cancel_row, text="音高",
                 bg=self.BG_COLOR, fg=self.ACCENT_COLOR,
                 font=self.app.button_font).pack(side="left")

        self.pitch_reset = tk.Frame(pitch_frame, bg=self.ACCENT_DARK,
                                    height=self._px(36))
        tk.Label(self.pitch_reset, text="重置", bg=self.ACCENT_DARK,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font_sm).pack(expand=True)

        pitch_row = tk.Frame(pitch_frame, bg=self.BG_COLOR)
        pitch_row.pack(fill="x", pady=(2, 0))
        self.pitch_var = tk.DoubleVar(value=0.0)
        self.pitch_scale = ttk.Scale(
            pitch_row, style="LRC.Horizontal.TScale", orient="horizontal",
            from_=-12, to=12, variable=self.pitch_var,
            command=self._on_pitch_changed)
        self.pitch_scale.pack(side="left", fill="x", expand=True)
        self.pitch_scale.bind("<ButtonPress-1>", self._on_pitch_press)
        self.pitch_scale.bind("<ButtonRelease-1>", self._on_pitch_release)
        self.pitch_preview = tk.Label(
            pitch_row, text="0", width=6, bg=self.BG_COLOR, fg=self.FG_COLOR,
            font=self.app.info_font, anchor="e")
        self.pitch_preview.pack(side="right", padx=(10, 0))

    def _build_volume(self, parent: tk.Frame) -> None:
        """音量区：无取消，拖动实时生效。"""
        vol_frame = tk.Frame(parent, bg=self.BG_COLOR)
        vol_frame.pack(side="top", fill="x")

        vol_title_row = tk.Frame(vol_frame, bg=self.BG_COLOR)
        vol_title_row.pack(fill="x")
        tk.Label(vol_title_row, text="音量", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font).pack(side="left")

        vol_slider_row = tk.Frame(vol_frame, bg=self.BG_COLOR)
        vol_slider_row.pack(fill="x", pady=(2, 0))
        self.vol_var = tk.DoubleVar(value=100.0)
        self.vol_scale = ttk.Scale(
            vol_slider_row, style="LRC.Horizontal.TScale", orient="horizontal",
            from_=0, to=100, variable=self.vol_var,
            command=self._on_vol_changed)
        self.vol_scale.pack(side="left", fill="x", expand=True)
        self.vol_preview = tk.Label(
            vol_slider_row, text="100%", width=6, bg=self.BG_COLOR,
            fg=self.FG_COLOR, font=self.app.info_font, anchor="e")
        self.vol_preview.pack(side="right", padx=(10, 0))

    def _build_advanced(self, parent: tk.Frame) -> None:
        """高级功能区：声道平衡 / 响度增益（含控制台/重置应用/重置按钮）。"""
        adv_frame = tk.Frame(parent, bg=self.BG_COLOR)
        adv_frame.pack(side="top", fill="x", pady=(18, 4))

        self.adv_cancel_row = tk.Frame(adv_frame, bg=self.BG_COLOR)
        self.adv_cancel_row.pack(fill="x")
        tk.Label(self.adv_cancel_row, text="高级功能", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font).pack(side="left")
        # 「重置」：声道平衡/响度增益恢复默认（V1.14.0 改为「↺」，背景透明）
        # 不用皮肤（V1.15.13：设置重置按钮不应用按钮皮肤）
        self.adv_reset_btn = SkinButton(
            self.adv_cancel_row, text="↺",
            command=self._on_reset_adv_all,
            no_skin=True,
            bg=self.BG_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", bd=0, highlightthickness=0, padx=6, pady=0)
        self.adv_reset_btn.pack(side="right")

        self.adv_reset = tk.Frame(adv_frame, bg=self.ACCENT_DARK,
                                  height=self._px(36))
        tk.Label(self.adv_reset, text="重置", bg=self.ACCENT_DARK,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font_sm).pack(expand=True)

        (self.balance_var, self.balance_scale,
         self.balance_val) = self._build_adv_slider(
            adv_frame, "声道平衡", -1.0, 1.0, 0.0,
            lambda v: f"{v:+.2f}", self._on_balance_changed, "balance")
        (self.gain_var, self.gain_scale,
         self.gain_val) = self._build_adv_slider(
            adv_frame, "响度增益", 0.0, 2.0, 1.0,
            lambda v: f"{v:.2f}x", self._on_gain_changed, "gain")

    def _build_adv_slider(self, parent, title, from_, to, default, fmt,
                          on_change, key, group: str = "adv"):
        """构建一行参数滑块（返回 var/scale/val）。

        group="adv"：拖动时在「高级功能」标题行覆盖蓝色重置条；
        group="lyric"：在「歌词选项」标题行覆盖；松手在条内则仅重置该项。
        """
        row = tk.Frame(parent, bg=self.BG_COLOR)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=title, bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, width=8,
                 anchor="w").pack(side="left")
        var = tk.DoubleVar(value=default)
        scale = ttk.Scale(row, style="LRC.Horizontal.TScale",
                          orient="horizontal", from_=from_, to=to,
                          variable=var, command=on_change)
        scale.pack(side="left", fill="x", expand=True)
        scale.bind("<ButtonPress-1>",
                   lambda e, k=key, g=group: self._on_slider_press(e, k, g))
        scale.bind("<ButtonRelease-1>",
                   lambda e, g=group: self._on_slider_release(e, g))
        val = tk.Label(row, text=fmt(default), width=6, bg=self.BG_COLOR,
                       fg=self.FG_COLOR, font=self.app.info_font, anchor="e")
        val.pack(side="right", padx=(10, 0))
        return var, scale, val

    def _build_options(self, parent: tk.Frame) -> None:
        """选项区：播放模式 / 置顶（无缝按钮组）。"""
        opt_frame = tk.Frame(parent, bg=self.BG_COLOR)
        opt_frame.pack(side="top", fill="x", pady=(18, 4))

        tk.Label(opt_frame, text="选项", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font, anchor="w").pack(anchor="w")

        # 播放模式：关闭（仅一首）/ 列表（列表循环）/ 单曲（单曲循环）/ 随机
        box = self._build_option_row(opt_frame, "模式")
        for text, mode in (("关闭", "single"), ("列表", "loop_all"),
                           ("单曲", "loop_one"), ("随机", "shuffle")):
            self.mode_btns[mode] = self._make_seam_button(
                box, text, lambda m=mode: self.app._set_play_mode(m))
        self.refresh_mode_buttons()

        # 全局模式：关 / 开（V1.12.0；仅列表/随机模式生效，其他模式置灰）
        # 位置：模式下方、置顶上方（V1.12.1；V1.15.15：开在右边）
        box = self._build_option_row(opt_frame, "全局")
        for text, val in (("关", False), ("开", True)):
            self.global_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_global_mode(v))
        self.refresh_global_buttons()

        # 置顶：关 / 开（V1.15.15：开在右边）
        box = self._build_option_row(opt_frame, "置顶")
        for text, val in (("关", False), ("开", True)):
            self.topmost_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_topmost(v))
        self.refresh_topmost_buttons()

        # IPC 服务开关已移至「其他 → 开发者选项」（V1.14.0）

    def _build_footer(self, parent: tk.Frame) -> None:
        """操作区底部（V1.12.0）：空出一行，再以灰色显示版本号与陪伴时长。"""
        from utils import APP_NAME, APP_VERSION
        footer = tk.Frame(parent, bg=self.BG_COLOR)
        footer.pack(side="top", fill="x", pady=(0, 12))
        # 空出一行
        tk.Frame(footer, bg=self.BG_COLOR,
                 height=self._px(18)).pack(fill="x")
        self.footer_version_var = tk.StringVar(
            value=f"{APP_NAME} V{APP_VERSION}")
        self.footer_company_var = tk.StringVar(value="")
        for var in (self.footer_version_var, self.footer_company_var):
            tk.Label(footer, textvariable=var, bg=self.BG_COLOR,
                     fg=self.FOOTER_FG, font=self.app.info_font,
                     anchor="w").pack(anchor="w", pady=(0, 2))
        self.set_footer_hours(0)

    def set_footer_hours(self, hours: int) -> None:
        """更新「Player已陪伴你X小时时光」（V1.12.0，同值跳过）。"""
        h = max(0, int(hours))
        if h == self._footer_hours:
            return
        self._footer_hours = h
        try:
            self.footer_company_var.set(f"Player已陪伴你{h}小时时光")
        except tk.TclError:
            pass

    def _build_lyric_options(self, parent: tk.Frame) -> None:
        """歌词选项区：歌词偏移 / 桌面歌词（锚点与位置）/ 透明度 / 宽度 / 字体。

        桌面歌词关闭时隐藏透明度/默认宽度/字体大小（及锚点与位置）行；
        自定义模式额外显示锚点九宫格与 X/Y 位置行（见 sync_lyric_custom_rows）。
        标题行右侧「重置」按钮一键恢复全部歌词选项默认值。
        """
        lyr_frame = tk.Frame(parent, bg=self.BG_COLOR)
        lyr_frame.pack(side="top", fill="x", pady=(18, 4))

        self.lyric_opt_cancel_row = tk.Frame(lyr_frame, bg=self.BG_COLOR)
        self.lyric_opt_cancel_row.pack(fill="x")
        tk.Label(self.lyric_opt_cancel_row, text="歌词选项",
                 bg=self.BG_COLOR, fg=self.ACCENT_COLOR,
                 font=self.app.button_font).pack(side="left")
        # 「↺」：全部歌词选项恢复默认（V1.14.0 文案与背景调整）；不用皮肤
        self.lyric_reset_btn = SkinButton(
            self.lyric_opt_cancel_row, text="↺",
            command=self._on_reset_lyric_all,
            no_skin=True,
            bg=self.BG_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", bd=0, highlightthickness=0, padx=6, pady=0)
        self.lyric_reset_btn.pack(side="right")
        # 「编辑歌词」：打开歌词编辑器（叠加在歌曲选择区；位于重置左侧）
        self.lyric_edit_btn = SkinButton(
            self.lyric_opt_cancel_row, text="编辑歌词",
            command=self.app._open_lyric_editor,
            bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", padx=6, pady=2)
        self.lyric_edit_btn.pack(side="right")

        self.lyric_opt_reset = tk.Frame(lyr_frame, bg=self.ACCENT_DARK,
                                        height=self._px(36))
        # 左半「重置」/ 右半「应用」（绿色，V1.12.15）：松手落在哪一半就执行哪个
        self.lyric_opt_reset_left = tk.Label(
            self.lyric_opt_reset, text="重置", bg=self.ACCENT_DARK,
            fg=self.ACCENT_COLOR,
            font=self.app.button_font_sm)
        self.lyric_opt_reset_left.pack(side="left", fill="both", expand=True)
        self.lyric_opt_apply = tk.Label(
            self.lyric_opt_reset, text="应用", bg=self.SUCCESS_BG,
            fg=self.SUCCESS_FG,
            font=self.app.button_font_sm)
        self.lyric_opt_apply.pack(side="left", fill="both", expand=True)

        # 歌词偏移（±600ms，10ms 步进）
        (self.lrc_offset_var, self.lrc_offset_scale,
         self.lrc_offset_val) = self._build_adv_slider(
            lyr_frame, "歌词偏移", -60, 60, 0,
            lambda v: f"{v*10}ms", self._on_lrc_offset_changed, "lrc",
            group="lyric")

        # 桌面歌词：关闭 / 顶部 / 底部 / 自定义
        box = self._build_option_row(lyr_frame, "桌面歌词")
        for text, mode in (("关闭", "off"), ("顶部", "top"),
                           ("底部", "bottom"), ("自定义", "custom")):
            self.lyric_mode_btns[mode] = self._make_seam_button(
                box, text, lambda m=mode: self.app._set_lyric_bar_mode(m))
        self._lyric_mode_row = self.lyric_mode_btns["off"].master.master
        self.refresh_lyric_mode_buttons()

        # 锚点（仅自定义模式显示）：3×3 小按钮组右对齐，行内/行间无缝
        self.lyric_anchor_row = tk.Frame(lyr_frame, bg=self.BG_COLOR)
        tk.Label(self.lyric_anchor_row, text="锚点", bg=self.BG_COLOR,
                 fg=self.FG_COLOR, font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        anchor_box = tk.Frame(self.lyric_anchor_row, bg=self.BG_COLOR)
        anchor_box.pack(side="right")
        for row_anchors in (("tl", "t", "tr"), ("l", "c", "r"),
                            ("bl", "b", "br")):
            line = tk.Frame(anchor_box, bg=self.BG_COLOR)
            line.pack(fill="x")            # 行间无缝：不设 pady
            for a in row_anchors:
                btn = SkinButton(
                    line, text=LYRIC_ANCHOR_SYMBOLS[a],
                    command=lambda x=a: self._on_anchor_click(x),
                    bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
                    font=self.app.button_font_sm,
                    activebackground=self.ACCENT_COLOR,
                    activeforeground=self.BG_COLOR,
                    relief="flat", bd=0, highlightthickness=0,
                    width=2, padx=self._px(2), pady=self._px(1))
                btn.pack(side="left")      # 行内无缝：不设 padx
                self.lyric_anchor_btns[a] = btn

        # X / Y 位置（仅自定义模式显示；范围随锚点与条尺寸重设）
        (self.lyric_x_var, self.lyric_x_scale,
         self.lyric_x_val) = self._build_adv_slider(
            lyr_frame, "X位置", -100, 100, 0,
            lambda v: f"{v:+.0f}", self._on_lyric_x_changed, "x",
            group="lyric")
        (self.lyric_y_var, self.lyric_y_scale,
         self.lyric_y_val) = self._build_adv_slider(
            lyr_frame, "Y位置", -100, 100, 0,
            lambda v: f"{v:+.0f}", self._on_lyric_y_changed, "y",
            group="lyric")

        # 透明度 / 默认宽度 / 字体大小（作用于桌面歌词条）
        (self.lyric_alpha_var, self.lyric_alpha_scale,
         self.lyric_alpha_val) = self._build_adv_slider(
            lyr_frame, "透明度", 30, 100, self.app._lyric_bar_alpha,
            lambda v: f"{v:.0f}%", self._on_lyric_alpha_changed, "alpha",
            group="lyric")
        (self.lyric_width_var, self.lyric_width_scale,
         self.lyric_width_val) = self._build_adv_slider(
            lyr_frame, "默认宽度", 10, 100, self.app._lyric_bar_width_pct,
            lambda v: f"{v:.0f}%", self._on_lyric_width_changed, "width",
            group="lyric")
        (self.lyric_font_var, self.lyric_font_scale,
         self.lyric_font_val) = self._build_adv_slider(
            lyr_frame, "字体大小", 12, 30, self.app._lyric_bar_font_size,
            lambda v: f"{v:.0f}px", self._on_lyric_font_changed, "font",
            group="lyric")

        # 依当前模式初始化显隐（关闭时隐藏参数行）
        self.sync_lyric_custom_rows()

    # ------------------------------------------------------------------
    # 「其他」区：实验性功能 / 开发者选项（V1.14.0）
    # ------------------------------------------------------------------

    def _build_other(self, parent: tk.Frame) -> None:
        """「其他」区：实验性功能（含自动翻译/自动字幕）、开发者选项（含 IPC/控制台）。"""
        from tran import ENGINE_LABELS, ENGINES

        other_frame = tk.Frame(parent, bg=self.BG_COLOR)
        other_frame.pack(side="top", fill="x", pady=(18, 4))
        self._other_frame = other_frame

        tk.Label(other_frame, text="其他", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR,
                 font=self.app.button_font, anchor="w").pack(anchor="w")

        # 实验性功能：关 / 开（默认关；开启需警告确认；V1.15.15 开在右边）
        box = self._build_option_row(other_frame, "实验性功能")
        self._other_exp_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.exp_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_experimental(v))

        # 歌词自动翻译（仅实验性开时显示）
        box = self._build_option_row(other_frame, "自动翻译")
        self._other_trans_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.trans_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_auto_translate(v))

        # 翻译引擎下拉（仅自动翻译开时显示）
        row = tk.Frame(other_frame, bg=self.BG_COLOR)
        self._other_engine_row = row
        tk.Label(row, text="翻译引擎", bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        try:
            style = ttk.Style()
            style.configure("LRC.TCombobox",
                            fieldbackground=self.SUBTLE_COLOR,
                            background=self.SUBTLE_COLOR,
                            foreground=self.FG_COLOR,
                            arrowcolor=self.FG_COLOR, borderwidth=0)
            style.map("LRC.TCombobox",
                      fieldbackground=[("readonly", self.SUBTLE_COLOR)],
                      foreground=[("readonly", self.FG_COLOR)],
                      selectbackground=[("readonly", self.SUBTLE_COLOR)],
                      selectforeground=[("readonly", self.FG_COLOR)])
            self.app.root.option_add(
                "*TCombobox*Listbox.background", self.SUBTLE_COLOR)
            self.app.root.option_add(
                "*TCombobox*Listbox.foreground", self.FG_COLOR)
            self.app.root.option_add(
                "*TCombobox*Listbox.selectBackground", self.ACCENT_COLOR)
            self.app.root.option_add(
                "*TCombobox*Listbox.selectForeground", self.BG_COLOR)
        except tk.TclError:
            pass
        self.trans_engine_var = tk.StringVar(
            value=ENGINE_LABELS.get(
                getattr(self.app, "translate_engine", "bing"), "Bing"))
        self.trans_engine_box = ttk.Combobox(
            row, textvariable=self.trans_engine_var, state="readonly",
            values=[ENGINE_LABELS[e] for e in ENGINES], width=10,
            style="LRC.TCombobox", font=self.app.button_font_sm)
        self.trans_engine_box.pack(side="right")
        self.trans_engine_box.bind("<<ComboboxSelected>>",
                                   self._on_engine_selected)

        # 自动字幕（听力辅助）：开启需警告（V1.14.3 接入语音转写）
        box = self._build_option_row(other_frame, "自动字幕")
        self._other_subtitle_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.subtitle_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_auto_subtitle(v))

        # 翻译并行度（1~10，默认 7；V1.14.3）
        row = tk.Frame(other_frame, bg=self.BG_COLOR)
        self._other_parallel_row = row
        tk.Label(row, text="并行", bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        self.trans_parallel_var = tk.DoubleVar(
            value=getattr(self.app, "translate_parallel", 7))
        self.trans_parallel_scale = ttk.Scale(
            row, style="LRC.Horizontal.TScale", orient="horizontal",
            from_=1, to=10, variable=self.trans_parallel_var,
            command=self._on_parallel_changed)
        self.trans_parallel_scale.pack(side="left", fill="x", expand=True)
        self.trans_parallel_scale.bind(
            "<ButtonRelease-1>", self._on_parallel_release)
        self.trans_parallel_val = tk.Label(
            row, text=str(getattr(self.app, "translate_parallel", 7)),
            width=6, bg=self.BG_COLOR, fg=self.FG_COLOR,
            font=self.app.info_font, anchor="e")
        self.trans_parallel_val.pack(side="right", padx=(10, 0))

        # 开发者选项：关 / 开（默认关、非持久化；关闭时重置子项；V1.15.15 开在右边）
        box = self._build_option_row(other_frame, "开发者选项")
        self._other_dev_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.dev_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_dev_options(v))

        # IPC 服务（V1.13.4；V1.14.0 移入开发者选项，仅开发者开时显示；V1.15.15 开在右边）
        box = self._build_option_row(other_frame, "IPC")
        self._other_ipc_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.ipc_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_ipc_enabled(v))
        self.refresh_ipc_buttons()

        # 控制台（仅开发者开时显示）：右侧按钮，点击时警告确认
        row = tk.Frame(other_frame, bg=self.BG_COLOR)
        self._other_console_row = row
        tk.Label(row, text="控制台", bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        self.console_btn = SkinButton(
            row, text="打开控制台",
            command=self.app._toggle_console_with_warning,
            bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", padx=6, pady=2)
        self.console_btn.pack(side="right")

        self.sync_other_rows()
        self.refresh_other_buttons()

    # ==================================================================
    # 构建：外观（主题 + 动画）——V1.15.8
    # ==================================================================

    def _build_appearance(self, parent: tk.Frame) -> None:
        """「外观」区（V1.15.8）：主题 + 动画档位（关闭 / 兼容 / 全开）。"""
        frame = tk.Frame(parent, bg=self.BG_COLOR)
        frame.pack(side="top", fill="x", pady=(18, 4))
        self._appearance_frame = frame

        tk.Label(frame, text="外观", bg=self.BG_COLOR,
                 fg=self.ACCENT_COLOR, font=self.app.button_font,
                 anchor="w").pack(anchor="w")

        # 主题（V1.15.6 起为按钮 → 打开全窗口主题选择界面）
        row = tk.Frame(frame, bg=self.BG_COLOR)
        self._appearance_theme_row = row
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text="主题", bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        self.theme_btn = SkinButton(
            row,
            text=f"{theme.label(getattr(self.app, 'theme_name', theme.CURRENT))}…",
            command=self.app._open_theme_picker,
            bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", padx=6, pady=2)
        self.theme_btn.pack(side="right")

        # 动画档位：关闭（含操作列表平滑 + 弹窗）/ 兼容（只关窗口滑动）/ 全开
        box = self._build_option_row(frame, "动画")
        self._appearance_anim_row = box.master
        for text, val in (("关闭", utils.ANIM_OFF),
                          ("兼容", utils.ANIM_COMPAT),
                          ("全开", utils.ANIM_FULL)):
            self.anim_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_anim_mode(v))
        self.refresh_anim_buttons()

        # 按钮皮肤开关（V1.15.15：动画下方；关在左、开在右；关闭后整个皮肤系统停用，
        # 主题预览界面也不显示皮肤）
        box = self._build_option_row(frame, "按钮皮肤")
        self._appearance_skin_row = box.master
        for text, val in (("关", False), ("开", True)):
            self.btn_skin_btns[val] = self._make_seam_button(
                box, text, lambda v=val: self.app._set_btn_skin_enabled(v))
        self.refresh_btn_skin_buttons()

    def refresh_btn_skin_buttons(self) -> None:
        """刷新「按钮皮肤」开关按钮高亮（V1.15.15）。"""
        cur = bool(getattr(self.app, "btn_skin_enabled", True))
        self._refresh_btn_group(self.btn_skin_btns, cur)

    def refresh_anim_buttons(self) -> None:
        """刷新「动画」三键高亮（V1.15.8）。"""
        cur = getattr(self.app, "anim_mode", utils.ANIM_FULL)
        for val, btn in self.anim_btns.items():
            active = (val == cur)
            try:
                btn.config(
                    bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                    fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def set_theme_display(self, name: str) -> None:
        """外部（启动恢复 / 选主题 / 重命名 / 删除）同步主题按钮显示（V1.15.6）。"""
        try:
            self.theme_btn.config(text=f"{theme.label(name)}…")
        except (AttributeError, tk.TclError):
            pass

    def _on_engine_selected(self, _event: tk.Event | None = None) -> None:
        """下拉选择翻译引擎（V1.14.0）。"""
        from tran import ENGINE_LABELS
        label = self.trans_engine_var.get()
        for eng, lbl in ENGINE_LABELS.items():
            if lbl == label:
                self.app._set_translate_engine(eng)
                return

    def _on_parallel_changed(self, value: str) -> None:
        """翻译并行度滑块（V1.14.3；V1.14.15 拖动中吸附到整数）。

        与音量/音高滑块一致：拖动过程中就吸附到整数格，不会停在半格上。
        """
        try:
            v = max(1, min(10, int(round(float(value)))))
        except (TypeError, ValueError):
            return
        try:
            # 拖动中实时吸附（与 _on_vol_changed 同做法：无条件回写整数值；
            # 若条件判断是否「已经是整数」会永远为真，等于没吸附）
            self.trans_parallel_var.set(v)
            self.trans_parallel_val.config(text=str(v))
        except (tk.TclError, ValueError):
            return
        if v != getattr(self.app, "translate_parallel", 7):
            self.app._set_translate_parallel(v)

    def _on_parallel_release(self, _event: tk.Event | None = None) -> None:
        """松手后把滑块对齐到整数值（拖动中不回写，V1.13.6 同理）。"""
        v = int(getattr(self.app, "translate_parallel", 7))
        try:
            if int(round(float(self.trans_parallel_var.get()))) != v:
                self.trans_parallel_var.set(v)
            self.trans_parallel_val.config(text=str(v))
        except (tk.TclError, ValueError):
            pass

    def sync_other_rows(self) -> None:
        """按开关状态重排「其他」区子行显隐（V1.14.0）。

        先全部 pack_forget 再按固定顺序重 pack，避免隐藏后重显导致行序错位。
        """
        exp = bool(getattr(self.app, "experimental_enabled", False))
        dev = bool(getattr(self.app, "dev_options_enabled", False))
        trans = exp and bool(getattr(self.app, "auto_translate_enabled", False))
        order = (
            (getattr(self, "_other_exp_row", None), True),
            (getattr(self, "_other_trans_row", None), exp),
            (getattr(self, "_other_engine_row", None), trans),
            (getattr(self, "_other_parallel_row", None), trans),
            (getattr(self, "_other_subtitle_row", None), exp),
            (getattr(self, "_other_dev_row", None), True),
            (getattr(self, "_other_ipc_row", None), dev),
            (getattr(self, "_other_console_row", None), dev),
        )
        for row, _ in order:
            if row is None:
                continue
            try:
                row.pack_forget()
            except tk.TclError:
                pass
        for row, show in order:
            if row is None or not show:
                continue
            try:
                row.pack(fill="x", pady=(2, 0))
            except tk.TclError:
                pass

    def _refresh_btn_group(self, btns: dict, current: bool) -> None:
        """按当前值刷新一组「开/关」按钮的高亮（V1.14.0）。"""
        for val, btn in btns.items():
            active = (bool(val) == bool(current))
            try:
                btn.config(
                    bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                    fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def refresh_other_buttons(self) -> None:
        """刷新「其他」区各开关按钮与引擎下拉（V1.14.0）。"""
        from tran import ENGINE_LABELS
        app = self.app
        self._refresh_btn_group(
            self.exp_btns, getattr(app, "experimental_enabled", False))
        self._refresh_btn_group(
            self.trans_btns, getattr(app, "auto_translate_enabled", False))
        self._refresh_btn_group(
            self.subtitle_btns, getattr(app, "auto_subtitle_enabled", False))
        self._refresh_btn_group(
            self.dev_btns, getattr(app, "dev_options_enabled", False))
        try:
            n = int(getattr(app, "translate_parallel", 7))
            if self.trans_parallel_val.cget("text") != str(n):
                self.trans_parallel_val.config(text=str(n))
            # 滑块位置也要跟随实际值（V1.14.15）：启动读配置后曾只改标签，
            # 滑块停在构建时的默认值上
            if int(round(float(self.trans_parallel_var.get()))) != n:
                self.trans_parallel_var.set(n)
        except (tk.TclError, ValueError):
            pass
        try:
            label = ENGINE_LABELS.get(
                getattr(app, "translate_engine", "bing"), "Bing")
            if self.trans_engine_var.get() != label:
                self.trans_engine_var.set(label)
        except (tk.TclError, AttributeError):
            pass

    def _build_reset_app(self, parent: tk.Frame) -> None:
        """「重置应用」按钮（V1.14.0）：面板最下方、居中、背景与主背景一致。"""
        wrap = tk.Frame(parent, bg=self.BG_COLOR)
        wrap.pack(side="top", fill="x", pady=(0, 16))
        self.reset_btn = SkinButton(
            wrap, text="重置应用",
            command=self.app._toggle_reset,
            no_skin=True,
            bg=self.BG_COLOR, fg=self.DANGER_FG,
            font=self.app.button_font_sm,
            activebackground=self.DANGER_BG, activeforeground=self.DANGER_FG,
            relief="flat", bd=0, highlightthickness=0, padx=10, pady=2)
        self.reset_btn.pack(anchor="center")

    def _build_option_row(self, parent: tk.Frame, title: str) -> tk.Frame:
        """「选项」区一行：左侧定宽标签 + 右侧无缝按钮容器（返回容器）。"""
        row = tk.Frame(parent, bg=self.BG_COLOR)
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text=title, bg=self.BG_COLOR, fg=self.FG_COLOR,
                 font=self.app.list_font, anchor="w",
                 width=8).pack(side="left")
        box = tk.Frame(row, bg=self.BG_COLOR)
        box.pack(side="right")
        return box

    def _make_seam_button(self, box: tk.Frame, text: str,
                          command) -> tk.Button:
        """创建无缝衔接小按钮（无间距无边框）并 pack 到按钮容器。"""
        b = SkinButton(
            box, text=text, command=command,
            bg=self.SUBTLE_COLOR, fg=self.FG_COLOR,
            font=self.app.button_font_sm,
            activebackground=self.ACCENT_COLOR,
            activeforeground=self.BG_COLOR,
            relief="flat", bd=0, highlightthickness=0,
            padx=self._px(8), pady=self._px(2))
        b.pack(side="left")   # 无缝衔接：按钮之间不留间距
        return b

    # ==================================================================
    # 倍速交互
    # ==================================================================

    def _on_speed_press(self, _event: tk.Event) -> None:
        """倍速拖动开始：拖拽条（左取消/右重置）覆盖标题行。"""
        if not self.app.engine.ready or not self.app.audio_path:
            return
        self._speed_dragging = True
        self.speed_drag_bar.place(in_=self.speed_cancel_row,
                                  relx=0, rely=0, relwidth=1, relheight=1)

    def _on_speed_changed(self, value: str) -> None:
        """倍速拖动中：仅更新预览（吸附到 0.05 步进），不生效。"""
        if not self._speed_dragging:
            return
        v = round(float(value) / 0.05) * 0.05
        self.speed_var.set(v)
        self.speed_preview.config(text=f"{v:.2f}x")

    def _on_speed_release(self, _event: tk.Event) -> None:
        """倍速拖动结束：左半取消回退 / 右半重置为 1.0x / 其余应用。"""
        if not self._speed_dragging:
            return
        self._speed_dragging = False
        self.speed_drag_bar.place_forget()
        side = self._pointer_side_in(self.speed_drag_bar)
        if side == "left":
            # 取消：回退到当前生效倍速
            v = self.app.engine.get_speed()
            self.speed_var.set(v)
            self.speed_preview.config(text=f"{v:.2f}x")
        elif side == "right":
            # 重置：回到默认 1.0x
            v = 1.0
            self.speed_var.set(v)
            self.app.engine.set_speed(v)
            self.speed_preview.config(text=f"{v:.2f}x")
        else:
            v = round(float(self.speed_var.get()) / 0.05) * 0.05
            self.speed_var.set(v)
            self.app.engine.set_speed(v)
        self.app._schedule_config_save()

    def _pointer_side_in(self, widget) -> str | None:
        """判断指针是否在控件内，并返回所在半区（'left'/'right'/None）。"""
        try:
            x = self.app.root.winfo_pointerx() - widget.winfo_rootx()
            y = self.app.root.winfo_pointery() - widget.winfo_rooty()
            if not (0 <= x <= widget.winfo_width()
                    and 0 <= y <= widget.winfo_height()):
                return None
            return "left" if x < widget.winfo_width() / 2 else "right"
        except Exception:
            return None

    # ==================================================================
    # 音量交互与预览
    # ==================================================================

    def _on_vol_changed(self, value: str) -> None:
        """音量变化：吸附到整数并实时生效（无取消功能）。"""
        v = int(round(float(value)))
        v = max(0, min(100, v))
        self.vol_var.set(v)
        self.app.engine.set_volume(v / 100.0)
        self.update_vol_preview()
        self.app._schedule_config_save()

    def update_vol_preview(self) -> None:
        """按音量×增益更新音量数值显示；增益≠1 时显示有效音量并置黄色。"""
        vol = int(round(float(self.vol_var.get())))
        gain = (self.app.engine.get_gain()
                if self.app.engine.backend == "sounddevice" else 1.0)
        if abs(gain - 1.0) < 1e-9:
            self.vol_preview.config(text=f"{vol}%", fg=self.FG_COLOR)
        else:
            eff = int(round(vol * gain))
            self.vol_preview.config(text=f"{eff}%", fg=self.WARN_FG)

    # ==================================================================
    # 音高（移调）交互
    # ==================================================================

    def _set_pitch_fix(self, on: bool) -> None:
        """设置保音高（V1.14.0：选项区「开/关」无缝按钮组）。"""
        on = bool(on)
        try:
            self.app.engine.set_pitch_fix(on)
        except Exception:
            pass
        self.refresh_pitch_fix_buttons()
        self.app._schedule_config_save()

    def refresh_pitch_fix_buttons(self) -> None:
        """刷新保音高按钮高亮（V1.14.0）。"""
        try:
            cur = bool(self.app.engine.get_pitch_fix())
        except Exception:
            cur = False
        for val, btn in self.pitch_fix_btns.items():
            active = (bool(val) == cur)
            try:
                btn.config(
                    bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                    fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def _on_pitch_press(self, _event: tk.Event) -> None:
        """音高滑块拖动开始：显示蓝色重置条覆盖标题行。"""
        if not self.app.engine.ready or not self.app.audio_path:
            return
        if self.app.engine.backend != "sounddevice":
            return
        self._pitch_dragging = True
        self.pitch_reset.place(in_=self.pitch_cancel_row,
                               relx=0, rely=0, relwidth=1, relheight=1)

    def _on_pitch_changed(self, value: str) -> None:
        """音高移调拖动中：吸附到整数半音并实时生效。"""
        if not self._pitch_dragging:
            return
        v = int(round(float(value)))
        v = max(-12, min(12, v))
        self.pitch_var.set(v)
        self.app.engine.set_pitch_shift(v)
        self.pitch_preview.config(text=f"{v:+d}", fg=self.pitch_color(v))

    def _on_pitch_release(self, _event: tk.Event) -> None:
        """音高滑块拖动结束：松手在重置条内则重置为 0，否则保持当前值。"""
        if not self._pitch_dragging:
            return
        self._pitch_dragging = False
        self.pitch_reset.place_forget()
        if self.app._is_pointer_in_cancel(self.pitch_reset):
            self.pitch_var.set(0)
            self.app.engine.set_pitch_shift(0)
            self.pitch_preview.config(text="+0", fg=self.FG_COLOR)
        self.app._schedule_config_save()

    def pitch_color(self, v: int) -> str:
        """音高移调数值颜色：偏离 0 越大越偏黄（警示）。"""
        p = min(1.0, abs(v) / 12.0)
        r = int(0xC8 + (0xFF - 0xC8) * p)
        g = int(0xC8 + (0xD5 - 0xC8) * p)
        b = int(0xC8 + (0x4F - 0xC8) * p)
        return "#{:02x}{:02x}{:02x}".format(r, g, b)

    # ==================================================================
    # 滑块交互（高级功能 / 歌词选项：蓝色「重置」条覆盖各自标题行）
    # ==================================================================

    def _on_slider_press(self, _event: tk.Event, key: str,
                         group: str) -> None:
        """滑块拖动开始：记录所在组与项，显示小组标题行的蓝色重置条。"""
        self._dragging_key = key   # V1.13.6：拖动中禁止回写 Scale 的 var
        if group == "adv":
            self._adv_dragging = True
            self._adv_active = key
            self.adv_reset.place(in_=self.adv_cancel_row,
                                 relx=0, rely=0, relwidth=1, relheight=1)
        else:
            self._lyric_opt_active = key
            # 记录拖动前的原值（「应用」时用它写入歌词文件，V1.12.15）
            self._lrc_drag_origin = float(self.app.lrc_offset)
            # 「应用」仅在调整歌词偏移时显示；其他项只显示占满整行的「重置」（V1.12.16）
            if key == "lrc":
                if not self.lyric_opt_apply.winfo_ismapped():
                    self.lyric_opt_apply.pack(side="left", fill="both",
                                              expand=True)
            else:
                self.lyric_opt_apply.pack_forget()
            self.lyric_opt_reset.place(in_=self.lyric_opt_cancel_row,
                                       relx=0, rely=0, relwidth=1,
                                       relheight=1)

    def _on_slider_release(self, _event: tk.Event, group: str) -> None:
        """滑块拖动结束：松手在重置条内则仅重置该项，否则保持当前值。"""
        # 先解除拖动锁定：此后的回写（重置/对齐）才能写入 var（V1.13.6）
        self._dragging_key = None
        if group == "adv":
            if not self._adv_dragging:
                return
            self._adv_dragging = False
            self.adv_reset.place_forget()
            if self.app._is_pointer_in_cancel(self.adv_reset):
                self._reset_adv(self._adv_active)
        else:
            key = self._lyric_opt_active
            # 必须先判定指针位置，再隐藏覆盖条：place_forget 后子控件
            # ismapped 变 0，会导致「应用」永远判定不成立（V1.12.17）
            in_reset = self.app._is_pointer_in_cancel(
                self.lyric_opt_reset_left)
            in_apply = (key == "lrc" and self.lyric_opt_apply.winfo_ismapped()
                        and self.app._is_pointer_in_cancel(self.lyric_opt_apply))
            self.lyric_opt_reset.place_forget()
            if in_reset:
                self._reset_lyric_opt(key)
            elif in_apply:
                # 应用：把拖动前的原值写入歌词文件（二次确认），V1.12.18 回退到 V1.12.15 语义
                origin = float(getattr(self, "_lrc_drag_origin", 0.0))
                self.set_lrc_offset_display(origin)
                self.app.lrc_offset = origin
                self.app._sync_lyrics(self.app._current_time())
                self.app._confirm_apply_lrc_offset(origin)
            if key == "width":
                # 宽度调整完成：重算并刷新 X/Y 范围与数值（拖动中不更新）
                self.app._finalize_lyric_bar_width()
            # 松手后把滑块对齐到取整后的实际值（拖动中已跳过回写，V1.13.6）
            if key == "alpha":
                self.set_lyric_alpha_display(
                    int(round(self.app._lyric_bar_alpha)))
            elif key == "width":
                self.set_lyric_width_display(
                    int(round(self.app._lyric_bar_width_pct)))
            elif key == "font":
                self.set_lyric_font_display(
                    int(round(self.app._lyric_bar_font_size)))
            self._lyric_opt_active = None

    def _reset_adv(self, key: str | None) -> None:
        """重置指定高级参数为默认值（仅当前正在调整的那一项）。"""
        if key == "balance":
            self.balance_var.set(0.0)
            self.app.engine.set_balance(0.0)
            self.balance_val.config(text="+0.00")
        elif key == "gain":
            self.gain_var.set(1.0)
            self.app.engine.set_gain(1.0)
            self.gain_val.config(text="1.00x", fg=self.FG_COLOR)
            self.update_vol_preview()
        self.app._schedule_config_save()

    def _reset_lyric_opt(self, key: str | None) -> None:
        """重置「歌词选项」指定参数为默认值（仅当前正在调整的那一项）。"""
        if key == "lrc":
            self.app.lrc_offset = 0
            self.lrc_offset_var.set(0)
            self.lrc_offset_val.config(text="0ms", fg=self.FG_COLOR)
            self.app._sync_lyrics(self.app._current_time())
            self.app._schedule_config_save()
        elif key == "alpha":
            self.app._set_lyric_bar_alpha(85)
        elif key == "width":
            self.app._set_lyric_bar_width(25)
        elif key == "font":
            self.app._set_lyric_bar_font_size(18)
        elif key == "x":
            self.app._set_lyric_bar_x(0)
            self.set_lyric_x_display(self.app._lyric_bar_x)
        elif key == "y":
            self.app._set_lyric_bar_y(0)
            self.set_lyric_y_display(self.app._lyric_bar_y)

    def _on_reset_adv_all(self) -> None:
        """「重置」（高级功能）：声道平衡/响度增益恢复默认。"""
        self._reset_adv("balance")
        self._reset_adv("gain")

    def _on_reset_lyric_all(self) -> None:
        """「重置」（歌词选项）：全部歌词选项恢复默认。

        桌面歌词关闭、锚点回到中间（锚点 setter 同时把 X/Y 归 0），
        歌词偏移/透明度/默认宽度/字体大小恢复默认；锚点最后设置，
        以基于最终宽度重算 X/Y 范围。
        """
        self.app._set_lyric_bar_mode("off")
        self._reset_lyric_opt("lrc")
        self._reset_lyric_opt("alpha")
        self._reset_lyric_opt("width")
        self._reset_lyric_opt("font")
        self.app._set_lyric_bar_anchor("c")
        # 模式关闭时行隐藏，需显式回写 X/Y 滑块显示
        self.set_lyric_x_display(self.app._lyric_bar_x)
        self.set_lyric_y_display(self.app._lyric_bar_y)

    def _on_lrc_offset_changed(self, value: str) -> None:
        """歌词偏移：正值=歌词延后，负值=歌词提前（步进 10ms）。"""
        v = round(float(value) / 1) * 1
        v = max(-60, min(60, v))
        # 指针落入「应用」区：回显拖动前的原值（V1.12.15 原方案；
        # V1.12.17 的「冻结最后拖到的值」已在 V1.12.18 回退）
        if (self._lyric_opt_active == "lrc"
                and self.app._is_pointer_in_cancel(self.lyric_opt_apply)):
            origin = float(getattr(self, "_lrc_drag_origin", 0.0))
            self.set_lrc_offset_display(origin)
            self.app.lrc_offset = origin
            self.app._sync_lyrics(self.app._current_time())
            return
        self.lrc_offset_var.set(v)
        self.app.lrc_offset = v
        self.lrc_offset_val.config(text=f"{v * 10}ms",
                                   fg=self.lrc_offset_color(v))
        self.app._sync_lyrics(self.app._current_time())
        self.app._schedule_config_save()

    def set_lrc_offset_display(self, v: float) -> None:
        """回写歌词偏移滑块与数值显示（同值不重设，防递归；V1.12.15）。"""
        iv = int(round(v))
        if int(round(float(self.lrc_offset_var.get()))) != iv:
            self.lrc_offset_var.set(iv)
        self.lrc_offset_val.config(text=f"{iv * 10}ms",
                                   fg=self.lrc_offset_color(iv))

    def lrc_offset_color(self, v: float) -> str:
        """歌词偏移数值颜色：随偏移量增大由灰转红（警示）。"""
        p = min(1.0, abs(v) / 60.0)
        r = int(0xC8 + (0xFF - 0xC8) * p)
        g = int(0xC8 + (0x55 - 0xC8) * p)
        b = int(0xC8 + (0x55 - 0xC8) * p)
        return "#{:02x}{:02x}{:02x}".format(r, g, b)
    # ---- 歌词条参数（透明度 / 默认宽度 / 字体大小）----

    def _on_lyric_alpha_changed(self, value: str) -> None:
        """歌词条透明度（30~100%，实时生效）。"""
        v = int(round(float(value)))
        v = max(30, min(100, v))
        self.set_lyric_alpha_display(v)
        self.app._set_lyric_bar_alpha(v)

    def _on_lyric_width_changed(self, value: str) -> None:
        """歌词条默认宽度（占屏 10~100%，拖动中实时生效）。"""
        v = int(round(float(value)))
        v = max(10, min(100, v))
        if v == self.app._lyric_bar_width_pct:
            return
        self.set_lyric_width_display(v)
        self.app._set_lyric_bar_width(v)

    def _on_lyric_font_changed(self, value: str) -> None:
        """歌词条字体大小（12~30px，拖动中实时生效）。"""
        v = int(round(float(value)))
        v = max(12, min(30, v))
        if v == self.app._lyric_bar_font_size:
            return
        self.set_lyric_font_display(v)
        self.app._set_lyric_bar_font_size(v)

    def set_lyric_alpha_display(self, v: int) -> None:
        """同步透明度滑块显示（同值时跳过；拖动中不写回 var，V1.13.6）。"""
        if self._dragging_key != "alpha":
            try:
                if int(round(float(self.lyric_alpha_var.get()))) != v:
                    self.lyric_alpha_var.set(v)
            except (tk.TclError, ValueError):
                pass
        self.lyric_alpha_val.config(text=f"{v}%")

    def set_lyric_width_display(self, v: int) -> None:
        """同步默认宽度滑块显示（同值时跳过；拖动中不写回 var，V1.13.6）。"""
        if self._dragging_key != "width":
            try:
                if int(round(float(self.lyric_width_var.get()))) != v:
                    self.lyric_width_var.set(v)
            except (tk.TclError, ValueError):
                pass
        self.lyric_width_val.config(text=f"{v}%")

    def set_lyric_font_display(self, v: int) -> None:
        """同步字体大小滑块显示（同值时跳过；拖动中不写回 var，V1.13.6）。"""
        if self._dragging_key != "font":
            try:
                if int(round(float(self.lyric_font_var.get()))) != v:
                    self.lyric_font_var.set(v)
            except (tk.TclError, ValueError):
                pass
        self.lyric_font_val.config(text=f"{v}px")

    # ---- 自定义锚点与 X/Y 位置 ----

    def _on_anchor_click(self, anchor: str) -> None:
        """选择九宫格锚点：X/Y 位置重置为 (0,0) 并重设滑块范围。"""
        self.app._set_lyric_bar_anchor(anchor)

    def _on_lyric_x_changed(self, value: str) -> None:
        """X 位置（px，相对锚点；轻量移动，超范围按缓存范围钳制）。"""
        v = int(round(float(value)))
        if v == self.app._lyric_bar_x:
            return
        self.app._set_lyric_bar_x(v)
        self.set_lyric_x_display(self.app._lyric_bar_x)

    def _on_lyric_y_changed(self, value: str) -> None:
        """Y 位置（px，相对锚点；轻量移动，超范围按缓存范围钳制）。"""
        v = int(round(float(value)))
        if v == self.app._lyric_bar_y:
            return
        self.app._set_lyric_bar_y(v)
        self.set_lyric_y_display(self.app._lyric_bar_y)

    def set_lyric_x_display(self, v: int) -> None:
        """同步 X 位置滑块显示（同值时跳过，避免递归触发）。"""
        if int(round(float(self.lyric_x_var.get()))) != v:
            self.lyric_x_var.set(v)
        self.lyric_x_val.config(text=f"{v:+.0f}")

    def set_lyric_y_display(self, v: int) -> None:
        """同步 Y 位置滑块显示（同值时跳过，避免递归触发）。"""
        if int(round(float(self.lyric_y_var.get()))) != v:
            self.lyric_y_var.set(v)
        self.lyric_y_val.config(text=f"{v:+.0f}")

    def refresh_lyric_anchor_buttons(self) -> None:
        """刷新锚点按钮组选中态：当前锚点高亮（ACCENT 底/深色字）。"""
        cur = self.app._lyric_bar_anchor
        for a, btn in self.lyric_anchor_btns.items():
            active = (a == cur)
            try:
                btn.config(bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                           fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def _apply_lyric_xy_ranges(self) -> None:
        """重设 X/Y 滑块可调范围（取 app 缓存值；本方法不重算范围）。"""
        xmin, xmax, ymin, ymax = self.app._lyric_bar_xy_ranges()
        try:
            self.lyric_x_scale.config(from_=xmin, to=xmax)
            self.lyric_y_scale.config(from_=ymin, to=ymax)
        except tk.TclError:
            pass

    def refresh_lyric_xy_ui(self) -> None:
        """轻量刷新 X/Y 滑块范围与数值显示（不重排行控件，宽度完成/锚点切换时调用）。"""
        self._apply_lyric_xy_ranges()
        self.set_lyric_x_display(self.app._lyric_bar_x)
        self.set_lyric_y_display(self.app._lyric_bar_y)

    def sync_lyric_custom_rows(self) -> None:
        """按当前模式刷新「歌词选项」行显隐、锚点高亮与 X/Y 范围。

        - 桌面歌词关闭：隐藏透明度/默认宽度/字体大小（及锚点与位置）行；
        - 顶部/底部：仅显示三条参数行（锚点与位置行隐藏）；
        - 自定义：额外显示锚点九宫格与 X/Y 位置行。
        """
        mode = self.app._lyric_bar_mode
        bar_on = (mode != "off")
        custom = (mode == "custom")
        order = (
            (self.lrc_offset_scale.master, (4, 0), True),
            (self._lyric_mode_row, (2, 0), True),
            (self.lyric_anchor_row, (2, 0), custom),
            (self.lyric_x_scale.master, (4, 0), custom),
            (self.lyric_y_scale.master, (4, 0), custom),
            (self.lyric_alpha_scale.master, (4, 0), bar_on),
            (self.lyric_width_scale.master, (4, 0), bar_on),
            (self.lyric_font_scale.master, (4, 0), bar_on),
        )
        for row, _, _ in order:
            if row is not None:
                try:
                    row.pack_forget()
                except tk.TclError:
                    pass
        for row, pady, visible in order:
            if row is not None and visible:
                try:
                    row.pack(fill="x", pady=pady)
                except tk.TclError:
                    pass
        if custom:
            self.refresh_lyric_xy_ui()
            self.refresh_lyric_anchor_buttons()

    def _on_balance_changed(self, value: str) -> None:
        """声道平衡：-1 全左，0 居中，+1 全右（仅 sounddevice）。"""
        if self.app.engine.backend != "sounddevice":
            return
        v = round(float(value) / 0.05) * 0.05
        v = max(-1.0, min(1.0, v))
        self.balance_var.set(v)
        self.app.engine.set_balance(v)
        self.balance_val.config(text=f"{v:+.2f}")
        self.app._schedule_config_save()

    def _on_gain_changed(self, value: str) -> None:
        """响度增益（前置放大）：1.0 原始，最高 2.0（+6dB，仅 sounddevice）。"""
        if self.app.engine.backend != "sounddevice":
            return
        v = round(float(value) / 0.05) * 0.05
        v = max(0.0, min(2.0, v))
        self.gain_var.set(v)
        self.app.engine.set_gain(v)
        self.gain_val.config(text=f"{v:.2f}x", fg=self.gain_color(v))
        self.update_vol_preview()  # 增益变化同步音量显示
        self.app._schedule_config_save()

    def gain_color(self, v: float) -> str:
        """增益数值颜色：低于 1 偏灰，高于 1 偏黄（警示提升）。"""
        p = max(-1.0, min(1.0, v - 1))
        if p <= 0:
            r = int(0xC8 + (0x6D - 0xC8) * abs(p))
            g = int(0xC8 + (0x6D - 0xC8) * abs(p))
            b = int(0xC8 + (0x6D - 0xC8) * abs(p))
        else:
            r = int(0xC8 + (0xFF - 0xC8) * abs(p))
            g = int(0xC8 + (0xD5 - 0xC8) * abs(p))
            b = int(0xC8 + (0x4F - 0xC8) * abs(p))
        return "#{:02x}{:02x}{:02x}".format(r, g, b)

    # ==================================================================
    # 按钮组刷新（app 状态变化时调用）
    # ==================================================================

    def refresh_lyric_mode_buttons(self) -> None:
        """刷新桌面歌词三按钮选中态：当前模式高亮（ACCENT 底/深色字）。"""
        for mode, btn in self.lyric_mode_btns.items():
            active = (mode == self.app._lyric_bar_mode)
            try:
                btn.config(bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                           fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def refresh_mode_buttons(self) -> None:
        """刷新模式按钮组选中态：当前模式高亮（ACCENT 底/深色字）。"""
        for mode, btn in self.mode_btns.items():
            active = (mode == self.app.play_mode)
            try:
                btn.config(bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                           fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass
        # 全局模式按钮的可用性随模式变化（V1.12.0）
        self.refresh_global_buttons()

    def refresh_global_buttons(self) -> None:
        """刷新全局模式按钮组（V1.12.0）：高亮当前值；非列表/随机模式时置灰。"""
        usable = self.app.play_mode in ("loop_all", "shuffle")
        for val, btn in self.global_btns.items():
            active = (bool(val) == bool(self.app.global_mode))
            try:
                btn.config(
                    state="normal" if usable else "disabled",
                    bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                    fg=self.BG_COLOR if active else self.FG_COLOR,
                    disabledforeground=self.DISABLED_FG)
            except tk.TclError:
                pass

    def refresh_ipc_buttons(self) -> None:
        """刷新 IPC 开关按钮组（V1.13.4）：高亮当前状态。"""
        running = getattr(self.app, "_ipc_server", None) is not None
        for val, btn in self.ipc_btns.items():
            active = (bool(val) == running)
            try:
                btn.config(
                    bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                    fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    def set_mode_buttons_state(self, state: str) -> None:
        """设置模式按钮组可用状态（歌词编辑器锁定期间置灰不可点）。"""
        for btn in self.mode_btns.values():
            try:
                btn.config(state=state, disabledforeground=self.DISABLED_FG)
            except tk.TclError:
                pass

    def refresh_topmost_buttons(self) -> None:
        """刷新置顶按钮组选中态：当前状态高亮（ACCENT 底/深色字）。"""
        for val, btn in self.topmost_btns.items():
            active = (bool(val) == bool(self.app.always_on_top))
            try:
                btn.config(bg=self.ACCENT_COLOR if active else self.SUBTLE_COLOR,
                           fg=self.BG_COLOR if active else self.FG_COLOR)
            except tk.TclError:
                pass

    # ==================================================================
    # 配置同步（启动恢复 / 重置默认共用）
    # ==================================================================

    def apply_values(self, *, speed: float, pitch_fix: bool, pitch_shift: int,
                     volume: int, lrc_offset: float, balance: float,
                     gain: float, lyric_alpha: int, lyric_width: int,
                     lyric_font: int) -> None:
        """把配置数值同步到控件显示（不触发回调、不保存）。"""
        self.speed_var.set(speed)
        self.speed_preview.config(text=f"{speed:.2f}x")

        self.pitch_var.set(pitch_shift)
        self.pitch_preview.config(text=f"{pitch_shift:+d}",
                                  fg=self.pitch_color(pitch_shift))
        self.refresh_pitch_fix_buttons()

        self.vol_var.set(volume)
        self.update_vol_preview()

        self.lrc_offset_var.set(lrc_offset)
        self.lrc_offset_val.config(
            text=f"{int(round(lrc_offset * 10))}ms",
            fg=self.lrc_offset_color(lrc_offset))

        self.balance_var.set(balance)
        self.balance_val.config(text=f"{balance:+.2f}")

        self.gain_var.set(gain)
        self.gain_val.config(text=f"{gain:.2f}x", fg=self.gain_color(gain))

        self.set_lyric_alpha_display(lyric_alpha)
        self.set_lyric_width_display(lyric_width)
        self.set_lyric_font_display(lyric_font)
