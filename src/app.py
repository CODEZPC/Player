"""音乐播放器主应用 —— UI 布局、交互逻辑、歌词同步。"""

import os
import random
import sys
import threading
import time
from bisect import bisect_right
import tkinter as tk
from tkinter import ttk, filedialog, font as tkfont

import btn_skin
import config_store
import theme
import tran
import utils
from operation_panel import OperationPanel
from lrc_parser import LrcParser
from audio_engine import AudioEngine
from cover_utils import (
    extract_cover_art, cover_to_tk_image, cover_to_fill_image)
from utils import (
    format_time,
    format_hms,
    read_text_file,
    get_duration_mutagen,
    make_progress_bar,
    status_sep,
    bind_tooltip,
    resource_path,
    slide_in,
    slide_out,
    APP_NAME,
    APP_VERSION,
)
from console import PlayerConsole
from lyric_editor import LyricEditor
from select_file import FileSelector
from theme_picker import ThemePicker
from btn_skin import SkinButton


# ===========================================================================
# 全局常量
# ===========================================================================

# 配色统一由 theme.py 提供（V1.15.3）：这些名字在本模块**导入时**从 theme 取，
# 因此 main.py 必须先 theme.apply(配置里的主题) 再导入本模块（换主题需重启）。
from theme import (                # noqa: E402  （配色常量集中在 theme.py）
    ACCENT_COLOR,
    ACCENT_DARK,
    BG_COLOR,
    DANGER_BG,
    DANGER_FG,
    DIALOG_ERROR_BG,
    DIALOG_ERROR_FG,
    DIALOG_INFO_BG,
    DIALOG_SUCCESS_BG,
    DIALOG_SUCCESS_FG,
    DIALOG_WARNING_BG,
    DIALOG_WARNING_FG,
    DISABLED_FG,
    ENTRY_BG,
    FG_COLOR,
    FOOTER_FG,
    MISSING_FG,
    SUBTLE_COLOR,
    SUCCESS_BG,
    SUCCESS_FG,
    TRANSLATION_COLOR,
)

TRANSLATION_PREFIX = "译："      # 旧版主界面翻译行前缀（V1.11.2；V1.12.12 起已不使用，保留以备回退）
BUTTON_WIDTH = 10
TICK_INTERVAL_MS = 10
OVERLAY_IDLE_HIDE_MS = 3000      # 浮层鼠标空闲后隐藏光标/跳转按钮的延迟（V1.12.13）
INIT_STATUS_TEXT = "正在初始化…"     # 预热完成前的状态栏提示（V1.9.2）

# 状态栏提示重复触发弹窗（V1.13.8）：同一文本在窗口内出现达到次数即弹一次
HINT_REPEAT_WINDOW_MS = 3000     # 重复判定时间窗
HINT_REPEAT_COUNT = 5            # 窗口内第 5 次弹窗

# 状态栏提示背景闪动（V1.13.6；V1.13.7 删除强调色停留）：白闪 → 直接中速淡出
STATUS_FLASH_WHITE_MS = 70       # 白闪持续
STATUS_FLASH_FADE_MS = 450       # 淡出总时长
STATUS_FLASH_STEP_MS = 24        # 淡出帧间隔
STATUS_FLASH_WHITE_COLOR = "#FFFFFF"   # 闪白色（与主题无关）

# 语音转写子进程轮询间隔（V1.14.7）：兼做「已用时长」刷新节拍
SUBTITLE_POLL_MS = 100
SUBTITLE_TICK_SEC = 1.0          # 「已用 x 秒」刷新间隔

# 全窗口弹窗配色（V1.12.16；V1.15.3 起随主题变化）：kind → (遮罩背景, 强调色)
DIALOG_KINDS = {
    "info":     (DIALOG_INFO_BG, ACCENT_COLOR),
    "question": (DIALOG_INFO_BG, ACCENT_COLOR),
    "success":  (DIALOG_SUCCESS_BG, DIALOG_SUCCESS_FG),
    "warning":  (DIALOG_WARNING_BG, DIALOG_WARNING_FG),
    "error":    (DIALOG_ERROR_BG, DIALOG_ERROR_FG),
    "danger":   (DIALOG_ERROR_BG, DIALOG_ERROR_FG),
}

PLAY_MODES = [
    ("列表循环", "loop_all"),
    ("单曲循环", "loop_one"),
    ("仅一首", "single"),
    ("随机播放", "shuffle"),
]

# 桌面歌词条「自定义」锚点（九宫格）→ 条左上角占 (屏宽-条宽)/(屏高-条高) 的比例
LYRIC_ANCHOR_FRAC = {
    "tl": (0.0, 0.0), "t": (0.5, 0.0), "tr": (1.0, 0.0),
    "l": (0.0, 0.5), "c": (0.5, 0.5), "r": (1.0, 0.5),
    "bl": (0.0, 1.0), "b": (0.5, 1.0), "br": (1.0, 1.0),
}

AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".flac"}


# ===========================================================================
# LrcPlayerApp
# ===========================================================================

class LrcPlayerApp:
    """歌词播放器主应用。"""

    def __init__(self, root: tk.Tk, initial_file: str | None = None) -> None:
        self.root = root
        try:
            self.root.iconbitmap(resource_path("MP.ico"))
        except Exception:
            pass  # 图标文件缺失时不阻塞启动
        # ---- 屏幕适配：屏幕 <1366x768 时整体缩小，避免溢出 ----
        self.screen_w = self.root.winfo_screenwidth()
        self.screen_h = self.root.winfo_screenheight()
        self.small_screen = self.screen_w < 1366 or self.screen_h < 768
        base_scale = min(1.0, self.screen_w / 1366.0, self.screen_h / 768.0)
        if self.small_screen:
            # 小屏：基础比例上再缩小 15%（×0.85），下限 0.65
            self.ui_scale = max(0.65, base_scale * 0.85)
        else:
            self.ui_scale = 1.0

        # 窗口标题（V1.11.1）：未加载曲目时「Player PRO Vx.y.z」，
        # 不再附加「缩小兼容模式」（小屏提示仅保留在状态栏）
        self._refresh_window_title()
        # 标题栏配色（V1.12.13）：等窗口映射后再调 DWM（自实现，不用 pywinstyles）
        self.root.after(0, self._apply_title_bar_style)
        self.root.configure(bg=BG_COLOR)
        self.root.minsize(self._px(1366), self._px(768))
        self.root.resizable(True, True)

        # ---- 按钮皮肤（V1.15.13）：随主题一起生效（重启后）----
        # 主题 key 对应的 json 同目录若有同名 zip → 启用（按钮自动贴边框拼图）
        # V1.15.15：「外观 → 按钮皮肤」开关（默认开；配置里的值随后由
        # _apply_config_values → _apply_btn_skin_enabled 应用）
        try:
            btn_skin.set_enabled(True)
            btn_skin.activate(theme.CURRENT)
        except Exception:
            pass

        # ---- 音频引擎 ----
        self.engine = AudioEngine()

        # ---- 音频状态 ----
        self.audio_path: str | None = None
        self.lrc_path: str | None = None
        self.duration: float | None = None
        # 引擎未就绪时挂起的待播文件（预热完成后重试，V1.9.2）
        self._pending_play_file: str | None = None

        # ---- 歌曲列表 ----
        # 多文件夹模型：folder_tabs 保存各已加载文件夹的扫描结果（缓存）；
        # audio_items / audio_root 恒指向"当前选中文件夹"，其余代码无需感知多文件夹。
        self.folder_tabs: list[dict] = []          # 每项 {path,title,items,status}
        self.active_folder_index: int | None = None
        self._folder_scan_gen: dict[str, int] = {}  # path -> 该文件夹扫描世代
        self._scanning_paths: set[str] = set()     # 正在后台扫描的文件夹(normcase)
        self._folder_hover_index: int | None = None
        self._folder_del_idx: int | None = None     # × 按钮当前所在行索引
        self._folder_title: str | None = None        # 当前选中文件夹显示标题
        self.audio_items: list[dict[str, str | int | None]] = []
        self.audio_root: str | None = None
        # 「默认播放列表」（V1.15.2）：文件夹列表最底部的一行，存放打开的单曲。
        # 它**不是** folder_tabs 的成员（保持既有索引运算不受影响），仅作为
        # 伪条目在 `_refresh_folder_list()` 末尾追加显示。
        self.default_tab: dict = {
            "path": None,
            "title": "默认播放列表",
            "items": [],
            "status": "ready",
            "kind": "default",
        }
        self.active_is_default = False      # 当前选中的是否为「默认播放列表」
        self._song_hover_index: int | None = None
        self._song_del_idx: int | None = None
        self.current_song_index: int | None = None
        self.viewed_song_index: int | None = None
        self._bg_cache_index = 0
        self._bg_cache_gen = 0
        self._first_scan_done = False
        self._reload_restore_path: str | None = None   # 重载后待恢复高亮的曲目（V1.12.15）
        self._info_req_id = 0
        self.interlude_items: list[dict] = []
        self._cover_photo = None
        self._tooltip = None  # 悬停提示窗口
        self._scan_total = 0
        self._scan_done = 0
        self._il_move_mode = False
        self._move_locked_index: int | None = None
        self._clear_confirm_active = False
        self._clear_confirm_timer: str | None = None

        # ---- IPC 服务（V1.13.4，运行时可开关，不持久化）----
        self._ipc_server = None
        self._ipc_thread: threading.Thread | None = None
        self._config_save_blocked = False    # IPC 关闭期间暂停写配置（V1.13.9）

        # ---- 其他：实验性功能 / 开发者选项（V1.14.0）----
        self.experimental_enabled = False      # 实验性功能（持久化）
        self._busy_status_text = ""            # 后台任务常驻状态（V1.14.2）
        self._busy_owner = ""                  # subtitle / translate（V1.14.6）
        self.translate_parallel = 7            # 翻译并行度 1~10（V1.14.3）
        # ---- 语音转写（自动字幕）——V1.14.7 改为独立子进程 ----
        self._subtitle_gen = 0                 # 转写世代（切歌/关闭即失效）
        self._subtitle_worker = None          # audio_to_text.SubtitleWorker（懒创建）
        self._subtitle_path = ""               # 正在转写的音频路径（空=无任务）
        self._subtitle_phase = ""              # prepare / transcribe
        self._subtitle_t0 = 0.0                # 任务开始时刻（算已用时长）
        self._subtitle_last_tick = 0.0         # 上次刷新已用时长的时刻
        self._subtitle_seg_text = ""           # 分段进度文本 "k/N"（V1.14.8）
        self._subtitle_partial: list = []      # 已到达的逐段结果（V1.14.9）
        # ---- 底部任务框（V1.14.14）：转写/翻译进度不再占用状态栏 ----
        self._tasks: dict[str, str] = {}       # 保序：任务 key → 显示文本
        self._task_boxes: dict[str, tuple] = {}  # key → (frame, label)，就地更新（V1.14.17）
        self._task_area_packed = False
        self._subtitle_poll_id = None          # 子进程消息轮询 after id
        self._prefetch_gen = 0                 # 预下载世代（V1.14.22）
        self._prefetch_poll_id = None          # 预下载进度轮询 after id
        self._prefetch_silent = False          # 预下载是否静默（启动恢复时 True）
        self._subtitle_cache: dict[str, list] = {}   # 路径 → 转写结果（本次运行内）
        self.auto_translate_enabled = False    # 歌词自动翻译（持久化）
        self.translate_engine = tran.DEFAULT_ENGINE   # bing / bilibili
        # 主题（V1.15.3）：实际生效的是启动时 theme.apply() 的那套，
        # 这里的值仅用于记住用户选择并回显到下拉框（换主题需重启）。
        self.theme_name = theme.CURRENT
        # 动画档位（V1.15.8：关闭 / 兼容 / 全开，立即生效，持久化）
        self.anim_mode = utils.ANIM_FULL
        # 按钮皮肤开关（V1.15.15：立即生效，持久化，默认开）
        self.btn_skin_enabled = True
        self.auto_subtitle_enabled = False     # 自动字幕（持久化；接口未接入）
        self.dev_options_enabled = False       # 开发者选项（**不持久化**）
        self._trans_gen = 0                    # 自动翻译世代（切歌/关闭即失效）
        self._trans_thread: threading.Thread | None = None
        # 翻译增量队列（V1.14.16）：逐段转写完的歌词可随时加入
        self._trans_queue: list[tuple[float, str]] = []
        self._trans_lock = threading.Lock()
        self._trans_done_ts: set[float] = set()   # 已翻译的时间戳（去重）
        self._trans_done_count = 0                # 本任务已完成行数（任务框显示）
        # 进度口径（V1.14.23）：total 只增不减（= 已入队总行数，含翻译中/跳过），
        # 避免并发中若干行「既不在队列也不在完成数」导致分母忽大忽小。
        self._trans_total_count = 0
        self._trans_inflight = 0                  # 已取出去翻译、尚未返回行数

        # ---- 歌词浮层 ----
        self._lyric_overlay = None  # 全窗口歌词浮层 Frame
        self._cover_fullscreen = None        # 全屏封面 Frame（V1.12.7）
        self._cover_fullscreen_photo = None  # 全屏封面图（防 GC）
        self._cover_esc_bind = None          # Esc 关闭绑定 id
        # 浮层底部进度块（V1.12.11）
        self._overlay_progress_bar = None
        self._overlay_progress_frac = -1.0
        # 浮层鼠标空闲自动隐藏（V1.12.13）
        self._overlay_idle_timer = None      # 空闲计时器 id
        self._overlay_cursor_hidden = False  # 当前是否已隐藏光标
        self._overlay_cursor_saved: list[tuple[tk.Misc, str]] = []
        self._overlay_event_binds: list[tuple[str, str]] = []
        # 全窗口弹窗开启标记（V1.12.16，防重入）
        self._dialog_open = False
        self._closing = False        # 正在关闭（V1.15.12：防止关窗后继续开模态）
        self._overlay_cover_photo = None
        self._overlay_lyric_vars: list[tk.StringVar] = []

        # ---- 桌面歌词条（独立置顶小窗，模式 off / top / bottom / custom）----
        self._lyric_bar: tk.Toplevel | None = None
        self._lyric_bar_label: tk.Label | None = None
        self._lyric_bar_var: tk.StringVar | None = None
        self._lyric_bar_mode = "off"
        self._lyric_bar_alpha = 85        # 歌词条透明度（30~100 %）
        self._lyric_bar_width_pct = 25    # 歌词条初始宽度（占屏幕 %）
        self._lyric_bar_font_size = 18    # 歌词条字体大小（px）
        self._lyric_bar_anchor = "c"      # 自定义锚点（九宫格：tl/t/tr/l/c/r/bl/b/br）
        self._lyric_bar_x = 0             # 自定义 X 偏移（px，相对锚点）
        self._lyric_bar_y = 0             # 自定义 Y 偏移（px，相对锚点）
        self._lyric_bar_size = (0, 0)     # 最近一次刷新后的条尺寸 (width, height)
        self._lyric_bar_text: str | None = None   # 条文本缓存（拖动中免重建主干行）
        self._lyric_xy_range: tuple[int, int, int, int] | None = None  # X/Y 范围缓存

        # ---- 播放状态 ----
        self.is_playing = False
        self.is_paused = False
        self.play_started_at: float | None = None
        self.base_time = 0.0
        self.lrc_offset = 0.0  # 歌词偏移（秒），正值=歌词延后，负值=歌词提前

        # ---- 歌词 ----
        self.lrc_lines: list[tuple[float, str]] = []
        self.lrc_times: list[float] = []
        # 翻译独立时间轴（V1.12.0：[tr mm:ss.xxx] 行，与主歌词分别解析）
        self.lrc_trans_lines: list[tuple[float, str]] = []
        self.lrc_trans_times: list[float] = []
        self._cur_trans_text = ""      # 当前已显示的翻译（变化才刷新控件）
        self._cur_trans_is_placeholder = False   # 显示内容是否为「下一句歌词」占位（V1.11.1）
        self.current_lrc_index = -1

        # ---- UI 状态 ----
        self.user_seeking = False
        self.always_on_top = False
        # 重量级模块预热是否完成（V1.9.2：完成前状态栏显示「正在初始化…」）
        self._preheat_done = False
        self.play_mode_index = 0
        self.play_mode = PLAY_MODES[self.play_mode_index][1]
        self.global_mode = False              # 全局模式（V1.12.0：跨文件夹切歌）
        self._play_mode_locked = False        # 歌词编辑器打开期间锁定播放模式
        self._play_mode_saved = self.play_mode  # 锁定前的模式（退出恢复用）
        self._played_seconds = 0.0            # 累计播放秒数（V1.12.0，持久化）
        self._footer_sec_snapshot = -1        # 底部陪伴时长上次刷新的整秒值（V1.12.0）
        self._status_hint_timer = None        # 状态栏临时提示定时器（V1.8.5）
        self._status_flash_id = None          # 状态栏背景闪动 after id（V1.13.6）
        self._hint_history: dict[str, list[float]] = {}   # 提示重复检测（V1.13.8）
        # 封面尺寸：与左栏上部底边对齐（V1.8.9，首次布局后由 _align_cover 校准）
        self._cover_size = self._px(205)

        # ---- 字体（小屏按 ui_scale 缩放）----
        # 内置字体（V1.13.1）：main.py 已尝试加载，这里兜底（幂等）；
        # 未加载时 _pick_font 会回退到系统字体
        utils.load_bundled_fonts()
        self.title_font = self._pick_font("江城圆体 600W", self._font_size(18))
        self.lyric_font = self._pick_font("江城圆体 600W", self._font_size(13))
        self.info_font = self._pick_font("江城圆体 600W", self._font_size(11))
        self.list_font = self._pick_font("江城圆体 600W", self._font_size(11))
        self.button_font = self._pick_font("江城圆体 600W", self._font_size(12))
        self.button_font_sm = self._pick_font("江城圆体 600W", self._font_size(10))
        self.overlay_name_font = self._pick_font("江城圆体 600W", self._font_size(20))
        self.overlay_artist_font = self._pick_font("江城圆体 600W", self._font_size(14))
        self.overlay_lyric_big_font = self._pick_font("江城圆体 600W", self._font_size(24))
        self.overlay_lyric_small_font = self._pick_font("江城圆体 600W", self._font_size(13))
        self.lyric_bar_font = self._pick_font(
            "江城圆体 600W", self._font_size(self._lyric_bar_font_size))
        # 翻译行字体（V1.11.0）：主界面 12 / 浮层 16（相对歌词行缩小）
        self.trans_font = self._pick_font("江城圆体 600W", self._font_size(12))
        self.overlay_trans_font = self._pick_font(
            "江城圆体 600W", self._font_size(16))

        # ---- 构建 ----
        self._configure_style()
        self._build_ui()
        # 启动即显示底部面板（文件夹列表 + 歌曲列表）：否则未打开文件夹时
        # 「尚未加载文件夹」提示根本看不到（V1.12.15）
        self._ensure_bottom_shown()

        # 探测在后台预热完成后进行（V1.9.0，见 _on_heavy_modules_ready）：
        # 正常启动为 pending（未探测）；仅「已探测且失败」时在此警告
        self._backend_warned = False
        if self.engine.backend == "none":
            self._disable_audio_controls()
            self.show_dialog("音频后端", "音频后端不可用（需 sounddevice）。",
                             kind="warning")
            self._backend_warned = True

        # 非 sounddevice 后端不支持倍速/保音高/平衡/增益，禁用对应控件
        if self.engine.backend != "sounddevice":
            self._disable_op_controls()

        # 未加载歌曲前统一禁用播放相关控件
        self._update_controls_state()

        # 启动恢复：读取 data.json 应用操作栏/模式/置顶，并计划后台恢复文件夹
        self._load_persisted_state()

        # 预热完成前的状态栏提示（V1.9.2；预热回调后刷新为「就绪」）
        self._refresh_idle_status()

        self.root.after(120, self._align_cover)   # 首次布局后校准封面（V1.8.9）

        self.root.after(TICK_INTERVAL_MS, self._tick)
        self._setup_keyboard_shortcuts()

        # 控制台（创建后隐藏，点击「控制台」按钮显示）
        self.console = PlayerConsole(self)
        self.console.win.withdraw()

        if initial_file and os.path.isfile(initial_file):
            # V1.15.2：启动时双击打开的单曲也纳入默认播放列表
            first = self._default_add_paths([initial_file])
            self._select_default_list()
            if self._load_audio_file(initial_file):
                self._auto_load_lrc(initial_file)
                self._highlight_song_index(first)
                self._play()   # 自动开始播放
            else:
                # 加载失败（极端瞬态）：挂起，预热完成后重试（V1.9.2）
                self._pending_play_file = initial_file

        # 内置字体加载失败提示（V1.13.1）：等主窗口显示后再弹窗
        if utils.FONT_LOAD_WARNING:
            self.root.after(
                400, lambda: self.show_dialog("内置字体", utils.FONT_LOAD_WARNING,
                                              kind="warning"))

        # 主题加载失败提示（V1.15.4）：配置的主题缺少字段/文件不存在时，
        # 启动时已回退内置「星夜蓝」，等主窗口显示后再告知用户
        if theme.CONFIG_ERROR:
            self.root.after(
                600, lambda: self.show_dialog("主题加载失败", theme.CONFIG_ERROR,
                                              kind="warning"))

    def handle_external_file(self, path: str) -> None:
        """外部进程打开文件时调用的入口（主线程执行）。"""
        if not os.path.exists(path):
            return
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if self._track_switch_guard("打开文件"):
            return          # 歌词编辑中：忽略外部打开（状态栏已提示）
        # V1.15.2：外部打开的单曲也纳入默认播放列表并定位高亮
        first = self._default_add_paths([path])
        self._select_default_list()
        if self._load_audio_file(path):
            self._auto_load_lrc(path)
            self._highlight_song_index(first)
            self._play()
        else:
            # 引擎尚未就绪（预热未完成等）：挂起，预热完成后重试（V1.9.2）
            self._pending_play_file = path

    # ==================================================================
    # IPC 服务（V1.13.4：可在运行时开关，不持久化）
    # ==================================================================

    def start_ipc_server(self, server=None) -> tuple[bool, str]:
        """启动 IPC 监听（accept 线程）。返回 (是否成功, 错误信息)。

        server 为启动最早期（main.py）已绑定的 socket（V1.8.7），
        主窗口构建期间到达的通知由 listen backlog 缓存，不会丢失；
        为 None 时此处重新绑定（端口被占用则失败）。
        """
        if self._ipc_server is not None:
            return True, ""
        import ipc
        srv = server if server is not None else ipc.create_server()
        if srv is None:
            return False, "端口已被其他程序或实例占用"
        self._ipc_server = srv
        self._ipc_thread = threading.Thread(
            target=self._ipc_listen_loop, args=(srv,), daemon=True)
        self._ipc_thread.start()
        self._refresh_ipc_ui()   # V1.13.5：启动时面板按钮需同步为「开」
        return True, ""

    def stop_ipc_server(self) -> None:
        """停止 IPC 监听并释放端口（V1.13.4）。"""
        srv = self._ipc_server
        self._ipc_server = None
        self._ipc_thread = None
        if srv is not None:
            try:
                srv.close()     # accept 抛 OSError，监听线程随即退出
            except OSError:
                pass

    def _refresh_ipc_ui(self) -> None:
        """同步选项区 IPC 开关按钮高亮（V1.13.5，op 未建时静默跳过）。"""
        op = getattr(self, "op", None)
        if op is None:
            return
        try:
            op.refresh_ipc_buttons()
        except Exception:
            pass

    def _ipc_listen_loop(self, srv) -> None:
        """IPC 服务端循环（后台线程）：SHOW 唤醒窗口 / OPEN 打开文件。"""
        import socket as _socket
        while self._ipc_server is srv:
            try:
                conn, _ = srv.accept()
            except _socket.timeout:
                continue
            except OSError:
                break           # socket 已被 stop_ipc_server 关闭
            except Exception:
                break
            try:
                data = conn.recv(1024).decode("utf-8", "ignore")
            except Exception:
                data = ""
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
            if not data:
                continue
            parts = data.split("|", 1)
            action = parts[0]
            path = parts[1] if len(parts) > 1 else ""
            try:
                if action == "SHOW":
                    self.root.after(0, self._bring_to_front)
                elif action == "OPEN" and path and os.path.exists(path):
                    self.root.after(
                        0, lambda p=path: self.handle_external_file(p))
            except Exception:
                pass
        try:
            srv.close()
        except OSError:
            pass

    def _bring_to_front(self) -> None:
        """把主窗口提到前台（IPC SHOW，主线程执行）。"""
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            self.root.attributes("-topmost", True)
            self.root.after(
                200, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _confirm_disable_ipc(self) -> bool:
        """关闭 IPC 前的警告确认（V1.13.9）。返回 True 表示确认关闭。"""
        if self._dialog_open:
            return False
        result = self.show_dialog(
            "关闭 IPC 服务",
            "关闭 IPC 的时段内将不记录配置，包括时长统计，\n"
            "直到重新开启 IPC，原有的配置将被覆盖。\n\n"
            "确定要关闭 IPC 服务吗？",
            kind="warning",
            buttons=(("确定", "yes"), ("取消", "no")))
        return result == "yes"

    def _set_ipc_enabled(self, on: bool) -> str:
        """开/关 IPC 服务（V1.13.4，不持久化）。返回提示文本。

        开启失败（端口被占用）时以全窗口弹窗报错，并保持关闭状态。
        V1.13.9：关闭前二次警告确认；关闭期间**不写配置**（含时长统计），
        重新开启时以当前内存状态覆盖写盘。
        """
        hint_kind = "info"
        if on:
            if self._ipc_server is not None:
                msg = "IPC 服务已处于开启状态"
            else:
                ok, err = self.start_ipc_server()
                if ok:
                    msg = "IPC 服务已开启"
                    hint_kind = "success"
                    if self._config_save_blocked:
                        # 恢复写盘：以本实例内存状态覆盖磁盘配置（V1.13.9）
                        self._config_save_blocked = False
                        try:
                            config_store.save(self._collect_persist())
                        except Exception:
                            pass
                        msg = "IPC 服务已开启，配置记录已恢复"
                else:
                    msg = f"IPC 服务开启失败：{err}"
                    hint_kind = "error"
                    self.show_dialog(
                        "IPC 服务",
                        f"无法开启 IPC 服务：{err}。\n\n"
                        "该端口（17345）已被其他程序或实例占用，"
                        "请关闭占用方后重试。",
                        kind="error")
        else:
            if self._ipc_server is None:
                msg = "IPC 服务已处于关闭状态"
            elif not self._confirm_disable_ipc():
                return ""           # 用户取消：保持开启，不输出提示
            else:
                self.stop_ipc_server()
                # 关闭后停止写盘（挂起中的保存也一并作废，V1.13.9）
                self._config_save_blocked = True
                self._config_save_pending = False
                msg = "IPC 服务已关闭（端口已释放，配置暂停记录）"
                hint_kind = "success"
        self._refresh_ipc_ui()
        self._hint_status(msg, kind=hint_kind)
        return msg

    # ==================================================================
    # 字体 & 样式
    # ==================================================================

    def _px(self, v: int, min_px: int = 0) -> int:
        """按 ui_scale 缩放像素尺寸（可设下限，如操作栏最小 260px）。"""
        return max(min_px, int(round(v * self.ui_scale)))

    def _font_size(self, n: int) -> int:
        """按 ui_scale 缩放字号（下限 8，避免过小）。"""
        return max(8, int(round(n * self.ui_scale)))

    def _pick_font(self, family: str, size: int, weight: str = "normal") -> tkfont.Font:
        """查找可用字体，降级到系统默认（字体族不存在时 Tk 会自行回退）。"""
        available = list(tkfont.families(self.root))
        lookup = {name.lower(): name for name in available}
        family = lookup.get(family.lower(), family)
        if family not in available:
            family = "Segoe UI" if "Segoe UI" in lookup.values() else "TkDefaultFont"
        return tkfont.Font(family=family, size=size, weight=weight)

    def _configure_style(self) -> None:
        """配置 ttk 控件主题与样式。"""
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "LRC.Horizontal.TScale",
            troughcolor=SUBTLE_COLOR,
            background=BG_COLOR,
        )
        style.configure(
            "LRC.Vertical.TScrollbar",
            troughcolor=BG_COLOR,
            background=SUBTLE_COLOR,
            bordercolor=BG_COLOR,
            arrowcolor=FG_COLOR,
            relief="flat",
        )
        style.map(
            "LRC.Vertical.TScrollbar",
            background=[("active", ACCENT_COLOR), ("!active", SUBTLE_COLOR)],
            arrowcolor=[("active", BG_COLOR), ("!active", FG_COLOR)],
        )

    # ==================================================================
    # UI 构建
    # ==================================================================

    def _build_ui(self) -> None:
        """左右双栏布局：左侧主控区，右侧封面+插播列表+按钮区。"""
        outer = tk.Frame(self.root, bg=BG_COLOR)
        outer.pack(fill="both", expand=True,
                   padx=self._px(18), pady=self._px(8))
        self._outer = outer   # 歌词编辑器面板的挂靠容器（V1.8.8）
        outer.columnconfigure(0, weight=1)
        outer.columnconfigure(1, weight=0)
        outer.rowconfigure(0, weight=1)

        # ---- 左栏 ----
        left_col = tk.Frame(outer, bg=BG_COLOR)
        left_col.grid(row=0, column=0, sticky="nsew")

        self._build_header(left_col)
        self._build_button_rows(left_col)

        # 拖拽取消条（初始隐藏，拖动进度条时显示）
        self._cancel_frame = tk.Frame(left_col, bg=DANGER_BG,
                                      height=self._px(40))
        self._cancel_label = tk.Label(
            self._cancel_frame, text="拖动到此处以取消",
            bg=DANGER_BG, fg=DANGER_FG, font=self.title_font)
        self._cancel_label.pack(expand=True)

        self._build_progress_bar(left_col)

        self.bottom_frame = tk.Frame(left_col, bg=BG_COLOR)
        self._build_bottom_panels(self.bottom_frame)

        # ---- 右栏（固定宽度；子控件为 pack，须用 pack_propagate 保持定宽）----
        # V1.11.1：220 → 240，保证正方形封面（高度≈231）左右不被裁切
        # V1.15.16：240 → 270（DPI 感知后封面边长=左栏上部高度=270，240 会把
        #           270×270 的封面左右各裁 15px → 右栏加宽 30px，空间从操作栏让出）
        right_col = tk.Frame(outer, bg=BG_COLOR, width=self._px(270))
        right_col.grid(row=0, column=1, sticky="nsew", padx=(self._px(12), 0))
        right_col.pack_propagate(False)
        self._build_right_column(right_col)

        # ---- 操作区（固定宽度：倍速 / 音量 / 高级功能）----
        # V1.15.15：默认分辨率 1280→1366 多出的 86px 全给操作栏（340 → 426）
        # V1.15.16：426 → 396（让 30px 给右栏；内容最大需求 355，仍富余 41px）
        op_col = tk.Frame(outer, bg=BG_COLOR, width=self._px(396, 260))
        op_col.grid(row=0, column=2, sticky="nsew", padx=(self._px(12), 0))
        op_col.pack_propagate(False)  # 子控件为 pack，须用 pack_propagate 保持定宽
        self.op_col = op_col   # 编辑器面板右边界参照（不覆盖操作区，V1.8.8）
        # 任务框区（V1.14.14）：必须先于 OperationPanel 建（pack 顺序决定优先级），
        # 无任务时高度为 0，不会占位；有任务时操作面板让出底部空间
        self._build_task_area(op_col)
        # 操作区面板（自包含滚动容器 + 倍速/音高/音量/高级/选项，见 operation_panel.py）
        self.op = OperationPanel(self, op_col)

        # ---- 状态栏 ----
        self._build_status_bar()

    # ---------------- 底部任务框（V1.14.14）----------------

    def _build_task_area(self, parent: tk.Frame) -> None:
        """创建底部任务框容器（转写/翻译进度展示区，V1.14.14）。

        配色参考全窗口弹窗：`DIALOG_KINDS["info"]` 的深底 + 强调蓝边框。
        无任务时不 pack（不占高度）；有任务时以 `before=操作面板` 插在它前面，
        保证先分到空间、面板自动向上缩小。
        """
        self._task_area = tk.Frame(parent, bg=BG_COLOR)

    def _set_task(self, key: str, text: str) -> None:
        """新增/更新一个任务框（V1.14.14）；文本相同则不重绘。"""
        if not text:
            self._clear_task(key)
            return
        if self._tasks.get(key) == text:
            return
        self._tasks[key] = text
        self._sync_task_boxes()

    def _clear_task(self, key: str) -> None:
        """移除某个任务框（幂等）。"""
        if key in self._tasks:
            del self._tasks[key]
            self._sync_task_boxes()

    def _sync_task_boxes(self) -> None:
        """按 `_tasks` **就地**同步任务框（V1.14.17 修频闪）。

        旧实现在每次文本变化时销毁并重建全部方框，而进度每秒/每行都会变
        （转写已用时、翻译计数）——表现为框体不断闪烁。现改为：
        已存在的框只改 Label 文字，仅在任务增删时才创建/销毁。
        """
        area = getattr(self, "_task_area", None)
        if area is None:
            return
        boxes = self._task_boxes
        # 1) 移除已不存在的任务框
        for key in [k for k in boxes if k not in self._tasks]:
            frame, _label = boxes.pop(key)
            try:
                frame.destroy()
            except tk.TclError:
                pass
        # 2) 新增或就地更新
        panel_bg = DIALOG_KINDS["info"][0]        # 与全窗口弹窗同一深底
        for key, text in self._tasks.items():
            entry = boxes.get(key)
            if entry is None:
                frame = tk.Frame(area, bg=panel_bg,
                                 highlightbackground=ACCENT_COLOR,
                                 highlightcolor=ACCENT_COLOR,
                                 highlightthickness=max(1, self._px(1)))
                label = tk.Label(frame, text=text, bg=panel_bg, fg=FG_COLOR,
                                 font=self.info_font, anchor="w",
                                 justify="left", padx=self._px(8),
                                 pady=self._px(4))
                label.pack(fill="x")
                frame.pack(fill="x", pady=(0, self._px(6)))
                boxes[key] = (frame, label)
            else:
                _frame, label = entry
                try:
                    if label.cget("text") != text:
                        label.config(text=text)
                except tk.TclError:
                    pass
        # 3) 区域显隐（仅在状态切换时 pack/pack_forget，避免重复重排）
        try:
            if not self._tasks:
                if self._task_area_packed:
                    area.pack_forget()
                    self._task_area_packed = False
            elif not self._task_area_packed:
                scroller = getattr(getattr(self, "op", None), "scroller", None)
                if scroller is not None:
                    # before= 操作面板：保持「任务区先分空间、面板占剩余高度」
                    area.pack(side="bottom", fill="x",
                              pady=(self._px(8), 0), before=scroller)
                else:
                    area.pack(side="bottom", fill="x", pady=(self._px(8), 0))
                self._task_area_packed = True
        except tk.TclError:
            pass

    def _build_status_bar(self) -> None:
        """窗口底部状态栏：程序状态、音频信息、音量、列表统计。"""
        bar = tk.Frame(self.root, bg=SUBTLE_COLOR, height=self._px(24))
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)

        status_font = tkfont.Font(family="江城圆体 600W", size=self._font_size(10))
        lbl_cfg = dict(bg=SUBTLE_COLOR, fg=FG_COLOR, font=status_font,
                       anchor="w", padx=6)

        # 程序状态 + 文字进度条（w=630：V1.12.16 就绪栏加宽到 3 倍）
        prog_frame = tk.Frame(bar, bg=SUBTLE_COLOR,
                              width=self._px(630), height=self._px(24))
        prog_frame.pack(side="left")
        prog_frame.pack_propagate(False)
        self._prog_var = tk.StringVar(value="就绪")
        prog_lbl = tk.Label(prog_frame, textvariable=self._prog_var, **lbl_cfg)
        prog_lbl.pack(fill="both", expand=True)
        bind_tooltip(prog_lbl, self._prog_var, self, status_font)
        self._prog_frame = prog_frame   # 提示背景闪动（V1.13.6）
        self._prog_lbl = prog_lbl

        status_sep(bar)

        # 音频设备（w=260，显示输出设备名）
        audio_frame = tk.Frame(bar, bg=SUBTLE_COLOR,
                               width=self._px(260), height=self._px(24))
        audio_frame.pack(side="left")
        audio_frame.pack_propagate(False)
        self._audio_var = tk.StringVar(value=self._read_audio_info())
        audio_lbl = tk.Label(audio_frame, textvariable=self._audio_var, **lbl_cfg)
        audio_lbl.pack(fill="both", expand=True)
        bind_tooltip(audio_lbl, self._audio_var, self, status_font)

        status_sep(bar)

        # 歌曲列表统计（w=130）
        list_frame = tk.Frame(bar, bg=SUBTLE_COLOR,
                              width=self._px(130), height=self._px(24))
        list_frame.pack(side="left")
        list_frame.pack_propagate(False)
        self._liststat_var = tk.StringVar(value="共 0 首")
        list_lbl = tk.Label(list_frame, textvariable=self._liststat_var, **lbl_cfg)
        list_lbl.pack(fill="both", expand=True)
        bind_tooltip(list_lbl, self._liststat_var, self, status_font)

        status_sep(bar)

        # 插播统计（w=180；V1.10.0 加宽防截断：
        # 「插播: N首 (hh:mm:ss)」实测最长约 166px，原 85px 会截断）
        il_frame = tk.Frame(bar, bg=SUBTLE_COLOR,
                            width=self._px(180), height=self._px(24))
        il_frame.pack(side="left")
        il_frame.pack_propagate(False)
        self._ilst_var = tk.StringVar(value="插播: 0")
        il_lbl = tk.Label(il_frame, textvariable=self._ilst_var, **lbl_cfg)
        il_lbl.pack(fill="both", expand=True)
        bind_tooltip(il_lbl, self._ilst_var, self, status_font)

        # 小屏：状态栏右侧黄色提示当前分辨率
        if self.small_screen:
            small_frame = tk.Frame(bar, bg=SUBTLE_COLOR,
                                   width=self._px(150), height=self._px(24))
            small_frame.pack(side="right")
            small_frame.pack_propagate(False)
            self._smallscr_var = tk.StringVar(
                value=f"小屏 {self.screen_w}x{self.screen_h}")
            small_lbl = tk.Label(small_frame, textvariable=self._smallscr_var,
                                 bg=SUBTLE_COLOR, fg=DIALOG_WARNING_FG,
                                 font=status_font, anchor="e", padx=6)
            small_lbl.pack(fill="both", expand=True)

        # 初始刷新
        self._refresh_status_bar()

    # ==================================================================
    # 键盘快捷键（Space / F11）
    # ==================================================================

    def _setup_keyboard_shortcuts(self) -> None:
        """全局键盘快捷键（已移除 Alt 快捷键）：Space 播放/暂停、F11 全屏。"""
        # Space → 播放/暂停
        self.root.bind("<space>",
                       lambda e: (self._toggle_play_pause(), "break")[1])
        # F11 → 全屏
        self.root.bind("<F11>",
                       lambda e: (self._toggle_fullscreen(), "break")[1])

    def _toggle_fullscreen(self) -> None:
        """切换全屏状态。

        Windows 上 Tk 进入全屏会自动置顶（-topmost），但退出全屏不会自动去掉。
        修复要点（覆盖"未开置顶也莫名置顶"等场景）：
        - 以 always_on_top（用户意图）为准记录/恢复，而非读取实际 -topmost，
          避免把 Windows 残留的置顶误记为用户意图；
        - 用户在全屏期间通过按钮/控制台改动置顶时（_topmost_edited_in_fullscreen），
          退出后尊重其最新意图，而不是被还原成进入前的旧状态；
        - 退出全屏时把实际 -topmost 强制同步回 always_on_top，杜绝残留置顶。
        """
        if self._dialog_open:      # 全窗口弹窗打开时不响应 F11（V1.12.20）
            return
        state = not bool(self.root.attributes("-fullscreen"))
        if state:
            # 进入全屏：记录用户当前的置顶意图，并复位"全屏期间改过置顶"标记
            self._saved_fullscreen_topmost = self.always_on_top
            self._topmost_edited_in_fullscreen = False
        self.root.attributes("-fullscreen", state)
        if not state:
            # 退出全屏：全屏期间改过则保留最新选择，否则恢复进入前意图
            if not getattr(self, "_topmost_edited_in_fullscreen", False):
                self.always_on_top = bool(
                    getattr(self, "_saved_fullscreen_topmost",
                            self.always_on_top))
            # 始终把实际置顶同步为用户意图，杜绝残留
            self.root.attributes("-topmost", self.always_on_top)
            self.op.refresh_topmost_buttons()
            # 退出全屏时 Windows 会重建窗口框并丢失 DWM 属性（标题栏变白），
            # 延迟一点重新应用配色（V1.12.14）
            self.root.after(60, self._apply_title_bar_style)

    def _build_header(self, parent: tk.Frame) -> None:
        """顶部：当前歌词行 + 音视频信息行。"""
        header = tk.Frame(parent, bg=BG_COLOR)
        header.pack(fill="x")

        self.now_line_var = tk.StringVar(value="未加载歌词")
        now_label = tk.Label(
            header,
            textvariable=self.now_line_var,
            bg=BG_COLOR,
            fg=FG_COLOR,
            font=self.title_font,
            anchor="w",
        )
        now_label.pack(fill="x")
        self.now_label = now_label   # 点击复制（V1.11.1）
        now_label.bind("<Button-1>", self._copy_current_lyric)

        # 翻译行（V1.11.0）：常驻占位（无翻译时留空，避免歌词/信息行跳动）
        self.trans_line_var = tk.StringVar(value="")
        self.trans_label = tk.Label(
            header,
            textvariable=self.trans_line_var,
            bg=BG_COLOR,
            fg=TRANSLATION_COLOR,
            font=self.trans_font,
            anchor="w",
        )
        self.trans_label.pack(fill="x")
        # 点击翻译行复制翻译文本（V1.11.1）
        self.trans_label.bind("<Button-1>", self._copy_current_translation)

        self.info_var = tk.StringVar(value="音频: --- | 歌词: ---/---")
        info_label = tk.Label(
            header,
            textvariable=self.info_var,
            bg=BG_COLOR,
            fg=FG_COLOR,
            font=self.info_font,
            anchor="w",
        )
        info_label.pack(fill="x", pady=(4, 6))

    # ------------------------------------------------------------------
    # 点击歌词复制（V1.11.1）
    # ------------------------------------------------------------------

    def _copy_to_clipboard(self, text: str) -> bool:
        """写入系统剪贴板（失败静默返回 False）。"""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            return True
        except tk.TclError:
            return False

    def _copy_current_lyric(self, _event: tk.Event | None = None) -> None:
        """点击当前歌词行：复制**整句主干歌词**（逐字中间态也复制完整句）。"""
        text = self._current_stem_text()
        if not text:
            self._hint_status("当前无歌词可复制", kind="warning")
            return
        if self._copy_to_clipboard(text):
            self._hint_status("已复制歌词到剪贴板", kind="success")

    def _copy_current_translation(
            self, _event: tk.Event | None = None) -> None:
        """点击翻译行：复制当前翻译；无翻译（含「下一句」占位）时不复制。"""
        text = self._cur_trans_text.strip()
        if not text or self._cur_trans_is_placeholder:
            self._hint_status("当前无翻译可复制", kind="warning")
            return
        if self._copy_to_clipboard(text):
            self._hint_status("已复制翻译到剪贴板", kind="success")

    def _build_button_rows(self, parent: tk.Frame) -> None:
        """两行按钮区（V1.15.1：「打开…」跨 2 行，其余 6 个分两行排在右侧）。

        V1.15.1 起不再区分「打开文件 / 打开文件夹」——统一走
        `select_file.FileSelector`（窗口内全屏 Frame 浏览器，可混选）。
        包裹在容器中供取消条覆盖。
        """
        self._btn_container = tk.Frame(parent, bg=BG_COLOR)
        self._btn_container.pack(fill="x")
        btn_cfg = dict(
            bg=SUBTLE_COLOR,
            fg=FG_COLOR,
            font=self.button_font,
            width=BUTTON_WIDTH,
            activebackground=ACCENT_COLOR,
            activeforeground=BG_COLOR,
            relief="flat",
            padx=self._px(8),
            pady=self._px(5),
        )
        gap = self._px(6)

        # 网格：第 0 列 = 「打开…」（跨 2 行），第 1~3 列 = 其余 6 个按钮
        # weight 全为 0 → 各列宽度 = 按钮自身 `width=BUTTON_WIDTH`（与其他按钮
        # 保持一致、靠左排列，剩余空白留在右侧，与原 layout 视觉一致）
        self._btn_container.grid_columnconfigure(0, weight=0)
        for col in (1, 2, 3):
            self._btn_container.grid_columnconfigure(col, weight=0)

        # ---- 「打开…」：占 2 行高，宽度与其他按钮一致（V1.15.1 确认不加宽） ----
        # 只有它够高 → 唯一应用 shortside_mid 的按钮（V1.15.14）
        self.open_btn = SkinButton(
            self._btn_container, text="打开…", command=self._open_any,
            short_mid=True, **btn_cfg)
        self.open_btn.grid(row=0, column=0, rowspan=2, sticky="nsew",
                           padx=(0, gap), pady=0)

        # ---- 第一行（右侧 3 个） ----
        first_row = (
            ("prev_btn", "上一曲", self._prev_track),
            ("play_pause_btn", "播放", self._toggle_play_pause),
            ("next_btn", "下一曲", self._next_track),
        )
        for col, (attr, text, cmd) in enumerate(first_row, start=1):
            btn = SkinButton(self._btn_container, text=text, command=cmd,
                             **btn_cfg)
            btn.grid(row=0, column=col, sticky="ew",
                     padx=(0 if col == 1 else gap, 0), pady=(0, gap // 2))
            setattr(self, attr, btn)

        # ---- 第二行（右侧 3 个） ----
        second_row = (
            ("back_10s_btn", "后退10s", self._seek_back_10s),
            ("stop_btn", "停止", self._stop),
            ("forward_10s_btn", "前进10s", self._seek_forward_10s),
        )
        for col, (attr, text, cmd) in enumerate(second_row, start=1):
            btn = SkinButton(self._btn_container, text=text, command=cmd,
                             **btn_cfg)
            btn.grid(row=1, column=col, sticky="ew",
                     padx=(0 if col == 1 else gap, 0), pady=(gap // 2, 0))
            setattr(self, attr, btn)

    def _build_progress_bar(self, parent: tk.Frame) -> None:
        """进度条 + 右侧时间标签。"""
        progress_row = tk.Frame(parent, bg=BG_COLOR)
        progress_row.pack(fill="x", pady=(8, 4))
        self._progress_row = progress_row   # 左栏上部底边参照（V1.8.9）

        self.seek_var = tk.DoubleVar(value=0.0)
        self.seek_scale = ttk.Scale(
            progress_row,
            style="LRC.Horizontal.TScale",
            orient="horizontal",
            from_=0.0,
            to=100.0,
            variable=self.seek_var,
            command=self._on_seek_changed,
        )
        self.seek_scale.pack(side="left", fill="x", expand=True)
        self.seek_scale.bind("<ButtonPress-1>", self._on_seek_press)
        self.seek_scale.bind("<ButtonRelease-1>", self._on_seek_release)

        # ---- 右侧时间显示（V1.15.2：定宽 + 三档信息）----
        # 宽度按最宽情形 "888:88/888:88" 定长（避免播放中数字变化导致进度条抖动），
        # 内部文字右对齐；窗口够宽时依次追加 " -01:45" 与百分比。
        # 百分比**单独放在自己的定宽容器**里（`pct_box`），这样它的宽度固定、
        # 显示/隐藏不影响时间容器内部的排版。
        # 判定规则（用户确认）：显示该档时，进度条右端仍须在**上方按钮区**的右侧。
        self._time_templates = (
            "888:88/888:88",
            "888:88/888:88 -888:88",
        )
        self._pct_template = "888.88%"
        self._time_pad = self._px(10)
        self._pct_pad = self._px(6)
        self._time_level = 0
        self._pct_shown = False
        self._time_widths = [self.info_font.measure(t) + 2 * self._time_pad
                             for t in self._time_templates]
        self._pct_width = (self.info_font.measure(self._pct_template)
                           + 2 * self._pct_pad)
        # 各档位需要的**总宽**（档 2 = 时间档 1 + 独立的百分比容器）
        self._level_widths = (self._time_widths[0],
                              self._time_widths[1],
                              self._time_widths[1] + self._pct_width)

        # 时间区外层容器：[时间定宽容器][百分比定宽容器]
        self.time_area = tk.Frame(progress_row, bg=BG_COLOR)
        self.time_area.pack(side="right", fill="y")

        self.time_var = tk.StringVar(value="00:00/--:--")
        # 定宽容器：宽度由 `_update_time_display_level()` 按档位设置
        self.time_box = tk.Frame(self.time_area, bg=BG_COLOR,
                                 width=self._time_widths[0],
                                 height=max(self._px(20), 1))
        self.time_box.pack(side="left", fill="y")
        self.time_box.pack_propagate(False)

        time_label = tk.Label(
            self.time_box,
            textvariable=self.time_var,
            bg=BG_COLOR,
            fg=FG_COLOR,
            font=self.info_font,
            padx=self._time_pad,
            anchor="e",
            cursor="hand2",
        )
        time_label.pack(side="right", fill="y")
        time_label.bind("<Button-1>", self._begin_time_edit)
        self.time_label = time_label

        # 点击时间标签 → 就地变输入框（V1.13.6，只编辑当前时间）
        self.time_entry = tk.Entry(
            self.time_box, bg=ENTRY_BG, fg=FG_COLOR, font=self.info_font,
            insertbackground=FG_COLOR, relief="flat", highlightthickness=1,
            highlightbackground=SUBTLE_COLOR, highlightcolor=ACCENT_COLOR,
            justify="right")
        self.time_entry.bind("<Return>", self._commit_time_edit)
        self.time_entry.bind("<Escape>", self._cancel_time_edit)
        self.time_entry.bind("<FocusOut>", self._cancel_time_edit)
        self._time_editing = False

        # 百分比：独立定宽容器（仅档 2 且有时长时显示，见 `_sync_time_region`）
        self.pct_var = tk.StringVar(value="")
        self.pct_box = tk.Frame(self.time_area, bg=BG_COLOR,
                                width=self._pct_width,
                                height=max(self._px(20), 1))
        self.pct_box.pack_propagate(False)
        self.pct_label = tk.Label(
            self.pct_box, textvariable=self.pct_var, bg=BG_COLOR,
            fg=FG_COLOR, font=self.info_font,
            padx=self._pct_pad, anchor="e")
        self.pct_label.pack(side="right", fill="y")

        progress_row.bind("<Configure>", self._on_progress_row_configure)

    def _on_progress_row_configure(self, event: tk.Event | None = None) -> None:
        """进度行尺寸变化 → 重新判定时间显示档位（V1.15.2）。

        `<Configure>` 回调里 `winfo_width()` 可能仍是旧值（布局尚未重排），
        因此优先使用事件自带的 `width`（就是本次的新宽度）。
        """
        width = getattr(event, "width", None) if event is not None else None
        self._update_time_display_level(row_width=width)

    def _update_time_display_level(self, row_width: int | None = None) -> None:
        """按可用宽度选择时间显示档位（0/1/2）并同步定宽容器宽度。

        判定（用户确认）：显示该档文本时，进度条右端仍须在上方按钮区右侧，
        即 `进度行宽 - 时间宽 >= 按钮区宽`。

        **按钮区宽必须用 `winfo_reqwidth()`**：`_btn_container` 是
        `pack(fill="x")`，`winfo_width()` 会随窗口拉伸等于整行宽，
        用它判定会导致 `行宽 - 时间宽 >= 行宽` 恒不成立（档位永远掉到 0，
        表现为「窗口拉伸后时间样式不变化」）。各列 `grid weight=0`，
        所以 `winfo_reqwidth()` 恒为 4 个按钮的真实总宽。
        """
        try:
            if row_width and int(row_width) > 1:
                row_w = int(row_width)
            else:
                row_w = self._progress_row.winfo_width()
            btn_w = self._btn_container.winfo_reqwidth()
        except (AttributeError, tk.TclError):
            return
        if row_w <= 1:
            return
        level = 0
        for candidate in (2, 1):
            if row_w - self._level_widths[candidate] >= btn_w:
                level = candidate
                break
        if level == self._time_level:
            self._sync_time_region()
            return
        self._time_level = level
        try:
            self.time_box.config(width=self._time_widths[min(level, 1)])
        except tk.TclError:
            pass
        self._sync_time_region()
        # 档位变化后立即用当前时间重绘（避免等到下一次 tick）
        try:
            self._set_time_display(self._current_time())
        except Exception:
            pass

    def _sync_time_region(self) -> None:
        """按档位与时长挂载/卸载「百分比」定宽容器（幂等，V1.15.2）。

        百分比独立成容器后，显示/隐藏只影响它与时间容器之间的排布，
        不会扰动时间容器内部（定宽 + 右对齐）。
        """
        want = self._time_level >= 2 and bool(self.duration)
        if want == self._pct_shown:
            return
        self._pct_shown = want
        try:
            if want:
                self.pct_box.pack(side="left", fill="y")
            else:
                self.pct_box.pack_forget()
                self.pct_var.set("")     # 隐藏时清空，避免残留旧百分比
        except (AttributeError, tk.TclError):
            pass

    def _set_time_display(self, current: float) -> None:
        """刷新时间区（时间文本 + 独立百分比容器），V1.15.2。"""
        self._sync_time_region()
        try:
            self.time_var.set(self._time_text(current))
        except tk.TclError:
            pass
        if self._pct_shown:
            try:
                self.pct_var.set(self._pct_text(current))
            except tk.TclError:
                pass

    def _time_text(self, current: float) -> str:
        """生成时间文本（不含百分比）。

        档位 0：`01:05/02:50`；档位 ≥1：`01:05/02:50 -01:45`
        （无时长时只显示基础档）。百分比由 `_pct_text` 单独提供。
        """
        cur = max(0.0, float(current or 0.0))
        dur = float(self.duration or 0.0)
        text = f"{format_time(cur)}/{format_time(self.duration)}"
        if dur <= 0:
            return text
        if self._time_level >= 1:
            text += f" -{format_time(max(0.0, dur - cur))}"
        return text

    def _pct_text(self, current: float) -> str:
        """生成百分比文本（不含前导空格，独立容器内右对齐）。"""
        cur = max(0.0, float(current or 0.0))
        dur = float(self.duration or 0.0)
        if dur <= 0:
            return ""
        return f"{min(100.0, cur / dur * 100.0):.2f}%"

    # ------------------------------------------------------------------
    # 时间输入（V1.13.6：点击播放条右侧时间就地编辑跳转）
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_time_text(text: str) -> float | None:
        """解析时间输入：纯秒（90）/ 分:秒（1:30）/ 分:秒.毫秒（1:30.500）。

        非法或负数返回 None。
        """
        s = (text or "").strip()
        if not s:
            return None
        try:
            if ":" in s:
                parts = s.split(":")
                if len(parts) != 2:
                    return None
                minutes = int(parts[0].strip())
                seconds = float(parts[1].strip())
                if minutes < 0 or seconds < 0:
                    return None
                return minutes * 60 + seconds
            val = float(s)
            return None if val < 0 else val
        except ValueError:
            return None

    def _begin_time_edit(self, _event: tk.Event | None = None) -> str:
        """点击时间标签：切换为输入框（只编辑当前时间，右侧总长不变）。"""
        if self._time_editing:
            return "break"
        if not getattr(self, "time_entry", None):
            return "break"
        if not self.audio_path:
            self._hint_status("尚未加载歌曲，无法输入时间", kind="warning")
            return "break"
        self._time_editing = True
        try:
            self.time_label.pack_forget()
            self.time_entry.delete(0, "end")
            self.time_entry.insert(0, format_time(self._current_time()))
            self.time_entry.pack(side="right", fill="both", expand=True,
                                 padx=self._px(2), pady=self._px(2))
            self.time_entry.focus_set()
            self.time_entry.select_range(0, "end")
        except tk.TclError:
            self._time_editing = False
        return "break"

    def _end_time_edit(self) -> None:
        """退出时间编辑状态（恢复为只读标签）。"""
        self._time_editing = False
        try:
            self.time_entry.pack_forget()
            self.time_label.pack(side="right", fill="y")
        except tk.TclError:
            pass

    def _cancel_time_edit(self, _event: tk.Event | None = None) -> str:
        """Esc / 失焦：放弃输入并恢复标签。"""
        if self._time_editing:
            self._end_time_edit()
        return "break"

    def _commit_time_edit(self, _event: tk.Event | None = None) -> str:
        """回车：解析输入并跳转（超出时长钳制到末尾）。"""
        if not self._time_editing:
            return "break"
        text = self.time_entry.get()
        self._end_time_edit()
        target = self._parse_time_text(text)
        if target is None:
            self._hint_status(
                "时间格式无效（可用 90 / 1:30 / 1:30.500）", kind="error")
            return "break"
        duration = float(self.duration or 0.0)
        if duration > 0:
            target = max(0.0, min(duration, target))
        self._seek_to(target)
        self._hint_status(f"已跳转到 {format_time(target)}", kind="success")
        return "break"

    def _build_bottom_panels(self, parent: tk.Frame) -> None:
        """底部纵向布局：中部（左=文件夹列表 + 右=歌曲列表）+ 歌曲信息条。"""
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        parent.rowconfigure(1, weight=0)
        parent.rowconfigure(2, weight=0)

        # ---- 中部：左=文件夹面板（新增，定宽），右=歌曲面板（可伸缩）----
        middle = tk.Frame(parent, bg=BG_COLOR)
        middle.grid(row=0, column=0, sticky="nsew")
        middle.columnconfigure(1, weight=1)
        middle.rowconfigure(0, weight=1)

        # 左侧文件夹面板
        folder_panel = tk.Frame(middle, bg=BG_COLOR, width=self._px(170, 120))
        folder_panel.grid(row=0, column=0, sticky="nsew", padx=(0, self._px(8)))
        folder_panel.pack_propagate(False)
        self._build_folder_panel(folder_panel)

        # 右侧歌曲面板
        song_panel = tk.Frame(middle, bg=BG_COLOR)
        song_panel.grid(row=0, column=1, sticky="nsew")

        self._songlist_label = tk.Label(
            song_panel, text="歌曲列表", bg=BG_COLOR, fg=FG_COLOR,
            font=self.list_font, anchor="w")
        self._songlist_label.pack(anchor="w")

        list_inner = tk.Frame(song_panel, bg=BG_COLOR)
        list_inner.pack(fill="both", expand=True)

        self.song_list = tk.Listbox(
            list_inner,
            bg=BG_COLOR, fg=FG_COLOR, font=self.list_font,
            selectbackground=ACCENT_COLOR, selectforeground=BG_COLOR,
            highlightthickness=0, relief="flat", activestyle="none",
            exportselection=False,
        )
        self.song_list.pack(side="left", fill="both", expand=True)
        self.song_list.bind("<<ListboxSelect>>", self._on_song_select)
        # 悬浮 × 删除按钮（V1.15.2）：「默认播放列表」下从列表移除该歌曲
        self._song_inner = list_inner
        self.song_list.bind("<Motion>", self._on_song_motion)
        self.song_list.bind("<Leave>", self._on_song_leave)
        self._song_del_btn = SkinButton(
            list_inner, text="×", command=self._remove_hover_song,
            bg=SUBTLE_COLOR, fg=DANGER_FG,
            activebackground=DANGER_BG, activeforeground=DANGER_FG,
            relief="flat", bd=0, padx=0, pady=0, font=self.list_font)
        self._song_del_btn.place_forget()
        self._song_del_btn.bind("<Enter>", self._on_song_del_enter)
        self._song_del_btn.bind("<Leave>", self._on_song_del_leave)

        song_scroll = ttk.Scrollbar(
            list_inner, command=self.song_list.yview, style="LRC.Vertical.TScrollbar")
        song_scroll.pack(side="right", fill="y")
        self.song_list.config(yscrollcommand=song_scroll.set)

        # ---- 分隔线 ----
        sep = tk.Frame(parent, bg=SUBTLE_COLOR, height=1)
        sep.grid(row=1, column=0, sticky="ew", pady=(4, 2))

        # ---- 歌曲信息条（全宽，grid 流式布局）----
        info_outer = tk.Frame(parent, bg=BG_COLOR)
        info_outer.grid(row=2, column=0, sticky="ew")

        # V1.15.15：去掉「文件名」，剩余 6 项排 2 行 × 3 列；三栏等宽（uniform 均分）
        for _c in range(3):
            info_outer.columnconfigure(_c, weight=1, uniform="songinfo")

        self.song_info_labels: dict[str, tk.StringVar] = {}
        self._song_info_val_widgets: dict[str, tk.Label] = {}
        info_fields = [
            ("时长", 0, 0), ("格式", 0, 1), ("文件大小", 0, 2),
            ("专辑", 1, 0), ("音轨号", 1, 1), ("歌词", 1, 2),
        ]
        for field, row, col in info_fields:
            seg = tk.Frame(info_outer, bg=BG_COLOR)
            # sticky=ew 撑满列宽；grid_propagate(False) + 固定高 → 文本过长也只裁剪不擾列
            seg.grid(row=row, column=col, sticky="ew",
                     padx=(0 if col == 0 else 12, 0), pady=1)
            seg.configure(height=self._px(22))
            seg.grid_propagate(False)

            key_lbl = tk.Label(
                seg, text=f"{field}:", bg=BG_COLOR, fg=ACCENT_COLOR,
                font=self.info_font, anchor="w")
            key_lbl.pack(side="left")

            var = tk.StringVar(value="-")
            val_lbl = tk.Label(
                seg, textvariable=var, bg=BG_COLOR, fg=FG_COLOR,
                font=self.info_font, anchor="w")
            val_lbl.pack(side="left", padx=(2, 0))
            self.song_info_labels[field] = var
            self._song_info_val_widgets[field] = val_lbl

            # 悬停显示完整文本
            bind_tooltip(val_lbl, var, self, self.info_font)

        # 初始化空列表
        self._refresh_song_list()

    def _build_folder_panel(self, parent: tk.Frame) -> None:
        """左侧文件夹面板：标题 + 文件夹 Listbox + 悬浮删除(×)按钮。

        每个文件夹一行；鼠标悬浮到某行时该行右端显示 ×，点击删除该文件夹
        （正在播放其中的歌曲时保留播放，仅移除列表条目）。
        """
        tk.Label(parent, text="文件夹", bg=BG_COLOR, fg=FG_COLOR,
                 font=self.list_font, anchor="w").pack(anchor="w")

        # 「重载」按钮（V1.12.15）：重新扫描全部文件夹，应对文件新增/删除；
        # 先 pack 在底部，列表区域自然缩短一点高度
        self.folder_reload_btn = SkinButton(
            parent, text="重载", command=self._reload_all_folders,
            bg=SUBTLE_COLOR, fg=FG_COLOR,
            activebackground=ACCENT_COLOR, activeforeground=BG_COLOR,
            relief="flat", bd=0, padx=6, pady=2,
            font=self.button_font_sm)
        self.folder_reload_btn.pack(side="bottom", fill="x", pady=(4, 0))

        inner = tk.Frame(parent, bg=BG_COLOR)
        inner.pack(fill="both", expand=True, pady=(2, 0))
        self._folder_inner = inner      # × 按钮定位参照（V1.15.0：贴面板右缘）
        self.folder_list = tk.Listbox(
            inner,
            bg=BG_COLOR, fg=FG_COLOR, font=self.list_font,
            selectbackground=ACCENT_COLOR, selectforeground=BG_COLOR,
            highlightthickness=0, relief="flat", activestyle="none",
            exportselection=False,
        )
        self.folder_list.pack(side="left", fill="both", expand=True)
        fsb = ttk.Scrollbar(inner, command=self.folder_list.yview,
                            style="LRC.Vertical.TScrollbar")
        fsb.pack(side="right", fill="y")
        self.folder_list.config(yscrollcommand=fsb.set)

        self.folder_list.bind("<<ListboxSelect>>", self._on_folder_select)
        self.folder_list.bind("<Motion>", self._on_folder_motion)
        self.folder_list.bind("<Leave>", self._on_folder_leave)

        # 悬浮「×」删除按钮：作为 parent 子控件，按 Listbox 行坐标 place
        self._folder_del_btn = SkinButton(
            parent, text="×", command=self._remove_hover_folder,
            bg=SUBTLE_COLOR, fg=DANGER_FG,
            activebackground=DANGER_BG, activeforeground=DANGER_FG,
            relief="flat", bd=0, padx=0, pady=0, font=self.list_font)
        self._folder_del_btn.place_forget()
        self._folder_del_btn.bind("<Enter>", self._on_folder_del_enter)
        self._folder_del_btn.bind("<Leave>", self._on_folder_del_leave)
        self._folder_hover_index = None
        self._folder_del_idx = None
        self._refresh_folder_list()

    # ==================================================================
    # 多文件夹：刷新 / 添加 / 选中 / 删除
    # ==================================================================

    def _reload_all_folders(self) -> None:
        """重新扫描全部已打开文件夹，并检查默认播放列表可用性。

        V1.12.15：扫描不影响播放，完成后若正在播放的曲目仍在列表里
        则恢复高亮/选中（见 `_restore_reload_highlight`）。
        V1.15.2：同时重新检测「默认播放列表」里的文件是否仍存在。
        """
        if not self.folder_tabs and not self.default_tab["items"]:
            self._hint_status("尚未打开文件夹", kind="warning")
            return
        self._reload_restore_path = self.audio_path
        missing = self._check_default_missing()
        if self.folder_tabs:
            hint = f"正在重载 {len(self.folder_tabs)} 个文件夹…"
            if missing:
                hint = (f"正在重载 {len(self.folder_tabs)} 个文件夹"
                        f"（{missing} 个文件不可用）…")
        else:
            hint = f"默认播放列表有 {missing} 个文件不可用"
        self._hint_status(hint)
        for i in range(len(self.folder_tabs)):
            self._start_folder_scan(i)
        if self.active_is_default:
            self._refresh_song_list()

    def _refresh_folder_list(self) -> None:
        """重建文件夹列表显示（末尾追加「默认播放列表」）并同步高亮。"""
        self.folder_list.delete(0, "end")
        for tab in self.folder_tabs:
            title = tab.get("title") or os.path.basename(tab.get("path") or "")
            self.folder_list.insert("end", title)
        # 伪条目：默认播放列表始终位于最底部（V1.15.2）
        self.folder_list.insert("end", self.default_tab.get("title")
                                or "默认播放列表")
        if self.active_is_default:
            idx = len(self.folder_tabs)
            self.folder_list.selection_clear(0, "end")
            self.folder_list.selection_set(idx)
            try:
                self.folder_list.see(idx)
            except tk.TclError:
                pass
        elif self.active_folder_index is not None:
            self.folder_list.selection_clear(0, "end")
            self.folder_list.selection_set(self.active_folder_index)
            try:
                self.folder_list.see(self.active_folder_index)
            except tk.TclError:
                pass
        self._hide_folder_del()

    def _on_folder_select(self, _event: tk.Event | None = None) -> None:
        """文件夹列表选中变化 → 切换右侧显示的歌曲列表。"""
        sel = self.folder_list.curselection()
        if not sel:
            return
        index = sel[0]
        if index >= len(self.folder_tabs):
            self._select_default_list()      # 末行 = 默认播放列表（V1.15.2）
            return
        self._select_folder_by_index(index)

    def _on_folder_motion(self, event: tk.Event) -> None:
        """鼠标在文件夹列表移动：定位所在行，在行右端显示 ×（幂等防闪烁）。

        V1.15.2：末行为「默认播放列表」伪条目，该行**不显示** ×。
        """
        if not self.folder_tabs:
            return
        try:
            idx = self.folder_list.nearest(event.y)
        except tk.TclError:
            return
        if idx < 0 or idx >= len(self.folder_tabs):
            self._hide_folder_del()
            return
        try:
            bbox = self.folder_list.bbox(idx)
        except tk.TclError:
            bbox = None
        if not bbox:
            self._hide_folder_del()
            return
        # 同一行且按钮已显示 → 不再重复 place（避免鼠标微动时高频重绘闪烁）
        if (self._folder_hover_index == idx and self._folder_del_idx == idx
                and self._folder_del_btn.winfo_ismapped()):
            return
        self._folder_hover_index = idx
        self._folder_del_idx = idx
        _x, y, _w, h = bbox
        btn = self._folder_del_btn
        # 相对**面板**（inner）贴右定位（V1.15.0）：直接贴面板右缘。
        # V1.15.2：在 V1.15.1 基础上再左移 1px、上移 1px（用户目测微调）。
        btn.place(in_=self._folder_inner, relx=1.0, x=-self._px(19),
                  y=max(0, y), width=self._px(18), height=h + 1)
        btn.lift()

    def _on_folder_del_enter(self, _event: tk.Event | None = None) -> None:
        """鼠标进入 × 按钮：置顶保持可见（避免触发列表 Leave 而闪烁消失）。"""
        if self._folder_del_btn.winfo_ismapped():
            self._folder_del_btn.lift()

    def _on_folder_del_leave(self, _event: tk.Event | None = None) -> None:
        """鼠标离开 × 按钮：指针已不在其内则隐藏。"""
        if self._pointer_in_widget(self._folder_del_btn):
            return
        self._hide_folder_del()

    def _pointer_in_widget(self, widget) -> bool:
        """当前指针是否在某控件区域内。"""
        try:
            x = self.root.winfo_pointerx() - widget.winfo_rootx()
            y = self.root.winfo_pointery() - widget.winfo_rooty()
            return (0 <= x <= widget.winfo_width()
                    and 0 <= y <= widget.winfo_height())
        except Exception:
            return False

    def _hide_folder_del(self) -> None:
        """隐藏 × 并清空悬浮行记录（幂等）。"""
        try:
            self._folder_del_btn.place_forget()
        except tk.TclError:
            pass
        self._folder_hover_index = None
        self._folder_del_idx = None

    def _on_folder_leave(self, _event: tk.Event | None = None) -> None:
        """鼠标离开文件夹列表：若指针仍悬停在 × 上则保留，否则隐藏。"""
        if self._pointer_in_widget(self._folder_del_btn):
            return
        self._hide_folder_del()

    def _remove_hover_folder(self, _event: tk.Event | None = None) -> None:
        """删除当前悬浮行对应的文件夹（正在播放其中的歌曲时保留播放）。"""
        idx = self._folder_hover_index
        self._hide_folder_del()
        if idx is None:
            return
        if 0 <= idx < len(self.folder_tabs):      # 末行（默认播放列表）不可删
            self._remove_folder_by_index(idx)

    def _update_songlist_title(self) -> None:
        """更新右侧歌曲列表标题：显示当前选中文件夹名（或默认播放列表）。"""
        lbl = getattr(self, "_songlist_label", None)
        if lbl is None:
            return
        if self.active_is_default:
            lbl.config(text="歌曲列表 - 默认播放列表")
        elif (self.active_folder_index is not None
                and 0 <= self.active_folder_index < len(self.folder_tabs)):
            name = self.folder_tabs[self.active_folder_index].get("title") \
                or os.path.basename(
                    self.folder_tabs[self.active_folder_index].get("path")
                    or "")
            lbl.config(text=f"歌曲列表 - {name}")
        else:
            lbl.config(text="歌曲列表")

    def _select_default_list(self) -> None:
        """选中「默认播放列表」（V1.15.2）：右侧列表改为展示其中的单曲。"""
        self.active_is_default = True
        self.active_folder_index = None
        self.audio_root = None
        self.audio_items = self.default_tab["items"]
        self._folder_title = self.default_tab.get("title") or "默认播放列表"
        self._refresh_folder_list()
        self._update_songlist_title()

        playing_path = self.audio_path
        found = None
        if playing_path:
            for i, it in enumerate(self.audio_items):
                if it.get("path") == playing_path:
                    found = i
                    break
        if found is not None:
            self.current_song_index = found
            self.viewed_song_index = found
            self._refresh_song_list()
            self.song_list.selection_set(found)
            self.song_list.see(found)
            self._show_song_info_for_index(found)
        else:
            self.current_song_index = None
            self.viewed_song_index = None
            self.song_list.selection_clear(0, "end")
            self._clear_song_info()
            self._refresh_song_list()
        if self.audio_items and any(
                it.get("duration") is None and not it.get("missing")
                for it in self.audio_items):
            self._start_bg_cache()
        self._update_controls_state()
        self._refresh_status_bar()

    def _add_folder(self, folder: str) -> str:
        """把文件夹加入多文件夹列表并选中（若已存在仅选中缓存，不重扫）。

        返回提示文本。GUI「打开文件夹」与控制台 open <文件夹> 共用。
        """
        folder = os.path.abspath(os.path.expanduser(folder))
        if not os.path.isdir(folder):
            return "路径不存在或不是文件夹"
        key = os.path.normcase(os.path.abspath(folder))
        for i, tab in enumerate(self.folder_tabs):
            if os.path.normcase(os.path.abspath(
                    tab.get("path") or "")) == key:
                self._select_folder_by_index(i)
                self._schedule_config_save()
                return f"文件夹已在列表中，已切到: {os.path.basename(folder)}"
        tab = {
            "path": folder,
            "title": os.path.basename(folder) or folder,
            "items": [],
            "status": "loading",
        }
        self.folder_tabs.append(tab)
        self._refresh_folder_list()
        self._select_folder_by_index(len(self.folder_tabs) - 1)
        self._ensure_bottom_shown()
        self._start_folder_scan(len(self.folder_tabs) - 1)
        self._schedule_config_save()
        return f"已添加并开始扫描文件夹: {folder}"

    def _ensure_bottom_shown(self) -> None:
        """显示底部面板；首次加载时展开窗口并锁定最小宽度（小屏按比例缩放）。"""
        self.bottom_frame.pack(fill="both", expand=True, pady=(6, 0))
        self._align_cover()   # 封面与左栏上部底边对齐（幂等，V1.8.9）
        if not self._first_scan_done:
            self._first_scan_done = True
            # V1.15.15：默认分辨率 1366×768（与 minsize 同步）
            self.root.geometry(f"{self._px(1366)}x{self._px(768)}")
            self.root.minsize(self._px(1366), self._px(768))

    def _select_folder_by_index(self, index: int) -> None:
        """切换当前选中文件夹：把其缓存结果挂到 audio_items 并刷新右侧列表。"""
        if index < 0 or index >= len(self.folder_tabs):
            return
        self.active_is_default = False       # 选中真实文件夹（V1.15.2）
        self.active_folder_index = index
        tab = self.folder_tabs[index]
        self.audio_root = tab.get("path")
        self.audio_items = tab.get("items") or []
        self._folder_title = tab.get("title")
        self._refresh_folder_list()
        self._update_songlist_title()

        # 若正在播放的歌在当前文件夹里：定位高亮；否则清空列表选中态
        playing_path = self.audio_path
        found = None
        if playing_path:
            for i, it in enumerate(self.audio_items):
                if it.get("path") == playing_path:
                    found = i
                    break
        if found is not None:
            self.current_song_index = found
            self.viewed_song_index = found
            self._refresh_song_list()
            self.song_list.selection_set(found)
            self.song_list.see(found)
            self._show_song_info_for_index(found)
        else:
            self.current_song_index = None
            self.viewed_song_index = None
            self.song_list.selection_clear(0, "end")
            self._clear_song_info()
            self._refresh_song_list()
        # 缓存结果中若有未读取时长的项，补起后台时长缓存
        if self.audio_items and any(
                it.get("duration") is None for it in self.audio_items):
            self._start_bg_cache()
        self._update_controls_state()
        self._refresh_status_bar()

    def _remove_folder_by_index(self, index: int) -> None:
        """移除文件夹（仅移除列表条目；若正在播放其中的歌曲则保留播放）。"""
        if index < 0 or index >= len(self.folder_tabs):
            return
        was_active = (self.active_folder_index == index)
        removed = self.folder_tabs.pop(index)
        path = removed.get("path")
        if path:  # 中止该文件夹进行中的扫描
            self._folder_scan_gen.pop(os.path.normcase(path), None)
            self._folder_scan_gen.pop(path, None)
            self._scanning_paths.discard(
                os.path.normcase(os.path.abspath(path)))

        if self.active_folder_index is not None:
            if self.active_folder_index == index:
                self.active_folder_index = None
            elif self.active_folder_index > index:
                self.active_folder_index -= 1

        self._refresh_folder_list()
        self._schedule_config_save()

        if not was_active:
            return
        # 删除的是当前选中文件夹：切到相邻文件夹，或全部清空（播放仍保留）
        if self.folder_tabs:
            self._select_folder_by_index(min(index, len(self.folder_tabs) - 1))
        else:
            self.active_folder_index = None
            self.audio_root = None
            self.audio_items = []
            self.current_song_index = None
            self.viewed_song_index = None
            self.song_list.selection_clear(0, "end")
            self._clear_song_info()
            self._refresh_song_list()
            self._update_songlist_title()
            self._update_controls_state()
            self._refresh_status_bar()

    # ==================================================================
    # 默认播放列表（V1.15.2：文件夹列表最底部一行，存放打开的单曲）
    # ==================================================================

    def _make_default_item(self, path: str) -> dict:
        """构造默认播放列表条目（不读时长，交给 `_start_bg_cache` 后台补）。"""
        try:
            lrc = self._find_lrc_for_audio(path)
        except Exception:
            lrc = None
        return {
            "path": path,
            "lrc": lrc,
            "display": os.path.basename(path),
            "track": None,
            "album": None,
            "artist": None,
            "duration": None,
            "missing": not os.path.isfile(path),
        }

    def _default_index_of(self, path: str) -> int | None:
        """某路径在默认播放列表中的索引（不存在返回 None，按完整路径去重）。"""
        if not path:
            return None
        key = os.path.normcase(os.path.abspath(path))
        for i, item in enumerate(self.default_tab["items"]):
            other = item.get("path") or ""
            if other and os.path.normcase(os.path.abspath(other)) == key:
                return i
        return None

    def _default_add_paths(self, paths: list[str]) -> int | None:
        """把若干音频路径加入默认播放列表（按路径去重），返回首项索引。"""
        items = self.default_tab["items"]
        first: int | None = None
        added = False
        for path in paths:
            if not path:
                continue
            idx = self._default_index_of(path)
            if idx is None:
                items.append(self._make_default_item(path))
                idx = len(items) - 1
                added = True
            if first is None:
                first = idx
        if added:
            self._schedule_config_save()
            self._refresh_folder_list()
            if self.active_is_default:
                self._refresh_song_list()
        return first

    def _highlight_song_index(self, index: int | None) -> None:
        """在当前歌曲列表中选中并高亮某首（打开单曲后定位用）。"""
        if index is None or index < 0 or index >= len(self.audio_items):
            return
        self.current_song_index = index
        self.viewed_song_index = index
        try:
            self.song_list.selection_clear(0, "end")
            self.song_list.selection_set(index)
            self.song_list.see(index)
        except tk.TclError:
            return
        self._show_song_info_for_index(index)
        self._refresh_il_buttons()

    def _check_default_missing(self) -> int:
        """重新检测默认播放列表内文件可用性，返回不可用数量（V1.15.2）。"""
        count = 0
        for item in self.default_tab["items"]:
            path = item.get("path") or ""
            missing = not (path and os.path.isfile(path))
            item["missing"] = missing
            if missing:
                count += 1
        return count

    def _default_remove_index(self, index: int) -> None:
        """从默认播放列表移除某首歌（仅移除条目；正在播放则保留播放）。"""
        if not self.active_is_default:
            return
        items = self.default_tab["items"]
        if index < 0 or index >= len(items):
            return
        items.pop(index)
        if self.current_song_index is not None:
            if self.current_song_index == index:
                self.current_song_index = None
            elif self.current_song_index > index:
                self.current_song_index -= 1
        if self.viewed_song_index is not None:
            if self.viewed_song_index == index:
                self.viewed_song_index = None
                self._clear_song_info()
            elif self.viewed_song_index > index:
                self.viewed_song_index -= 1
        self._hide_song_del()
        self._refresh_song_list()
        self._schedule_config_save()

    def _clear_missing_from_default(self) -> None:
        """移除默认播放列表内**全部**不可用项（V1.15.2）。"""
        if not self.active_is_default:
            return
        items = self.default_tab["items"]
        keep = [it for it in items if not it.get("missing")]
        if len(keep) == len(items):
            return
        items[:] = keep
        playing = self.audio_path
        self.current_song_index = None
        if playing:
            for i, it in enumerate(items):
                if it.get("path") == playing:
                    self.current_song_index = i
                    break
        self.viewed_song_index = None
        self._clear_song_info()
        self._hide_song_del()
        self._refresh_song_list()
        self._schedule_config_save()

    def _on_missing_song_clicked(self, index: int) -> None:
        """点击不可用歌曲：全窗口弹窗（取消 / 清除 / 清除全部）。"""
        items = self.default_tab["items"]
        if not (0 <= index < len(items)):
            return
        if not items[index].get("missing"):
            return
        total = self._check_default_missing()
        if not total:
            self._refresh_song_list()
            return
        choice = self.show_dialog(
            "歌曲文件不可用",
            "歌曲文件不可用，此文件可能被移动/删除，"
            f"当前列表下共有{total}个文件不可用，是否清除？",
            kind="warning",
            buttons=(("清除全部", "clear_all"),
                     ("清除", "clear_one"),
                     ("取消", "cancel")),
        )
        if choice == "clear_all":
            self._clear_missing_from_default()
        elif choice == "clear_one":
            self._default_remove_index(index)

    # ---------- 歌曲列表行尾 ×（仅默认播放列表） ----------

    def _on_song_motion(self, event: tk.Event) -> None:
        """鼠标在歌曲列表移动：默认播放列表下在行右端显示 ×（V1.15.2）。"""
        if not self.active_is_default or not self.audio_items:
            self._hide_song_del()
            return
        try:
            idx = self.song_list.nearest(event.y)
        except tk.TclError:
            return
        if idx < 0 or idx >= len(self.audio_items):
            self._hide_song_del()
            return
        try:
            bbox = self.song_list.bbox(idx)
        except tk.TclError:
            bbox = None
        if not bbox:
            self._hide_song_del()
            return
        if (self._song_hover_index == idx and self._song_del_idx == idx
                and self._song_del_btn.winfo_ismapped()):
            return
        self._song_hover_index = idx
        self._song_del_idx = idx
        _x, y, _w, h = bbox
        btn = self._song_del_btn
        btn.place(in_=self._song_inner, relx=1.0, x=-self._px(19),
                  y=max(0, y), width=self._px(18), height=h + 1)
        btn.lift()

    def _on_song_del_enter(self, _event: tk.Event | None = None) -> None:
        """鼠标进入歌曲 × 按钮：置顶保持可见（避免列表 Leave 闪烁）。"""
        try:
            if self._song_del_btn.winfo_ismapped():
                self._song_del_btn.lift()
        except (AttributeError, tk.TclError):
            pass

    def _on_song_del_leave(self, _event: tk.Event | None = None) -> None:
        """鼠标离开歌曲 × 按钮：指针已不在其内则隐藏。"""
        if self._pointer_in_widget(self._song_del_btn):
            return
        self._hide_song_del()

    def _on_song_leave(self, _event: tk.Event | None = None) -> None:
        """鼠标离开歌曲列表：若指针仍悬停在 × 上则保留，否则隐藏。"""
        if self._pointer_in_widget(self._song_del_btn):
            return
        self._hide_song_del()

    def _hide_song_del(self) -> None:
        """隐藏歌曲行 × 并清空悬浮行记录（幂等）。"""
        try:
            self._song_del_btn.place_forget()
        except (AttributeError, tk.TclError):
            pass
        self._song_hover_index = None
        self._song_del_idx = None

    def _remove_hover_song(self, _event: tk.Event | None = None) -> None:
        """移除当前悬浮行对应的歌曲（默认播放列表）。"""
        idx = self._song_hover_index
        self._hide_song_del()
        if idx is None:
            return
        self._default_remove_index(idx)

    # ==================================================================
    # 右侧栏：封面 + 插播列表 + 按钮区
    # ==================================================================

    def _build_right_column(self, parent: tk.Frame) -> None:
        """构建右侧栏：专辑封面、插播列表（可伸展）、按钮区（底部固定）。"""
        btn_cfg = dict(
            bg=SUBTLE_COLOR, fg=FG_COLOR, font=self.button_font,
            activebackground=ACCENT_COLOR, activeforeground=BG_COLOR,
            relief="flat", padx=6, pady=4,
        )

        # ---- 按钮区 A（状态感知：1行全宽 + 2列等宽固定）----
        btn_frame = tk.Frame(parent, bg=BG_COLOR)
        btn_frame.pack(side="bottom", fill="x")

        self._btn_a = SkinButton(
            btn_frame, text="播放此首", command=self._play_viewed_song, **btn_cfg)
        self._btn_a.pack(fill="x", pady=1)

        row = tk.Frame(btn_frame, bg=BG_COLOR)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        row.columnconfigure(1, weight=1)

        self._btn_b = SkinButton(
            row, text="添加到插播", command=self._interlude_add,
            width=7, **btn_cfg)
        self._btn_b.grid(row=0, column=0, sticky="ew", padx=(0, 2), pady=1)

        self._btn_c = SkinButton(
            row, text="清除插播", command=self._il_clear_confirm,
            width=7, **btn_cfg)
        self._btn_c.grid(row=0, column=1, sticky="ew", padx=(2, 0), pady=1)

        # ---- 插播列表（可伸展，填充剩余空间）----
        il_frame = tk.Frame(parent, bg=BG_COLOR)
        il_frame.pack(side="bottom", fill="both", expand=True, pady=(0, 6))

        self._il_label = tk.Label(
            il_frame, text="插播列表", bg=BG_COLOR, fg=FG_COLOR,
            font=self.list_font, anchor="w")
        self._il_label.pack(anchor="w")

        self.interlude_list = tk.Listbox(
            il_frame,
            bg=BG_COLOR, fg=FG_COLOR, font=self.list_font,
            selectbackground=ACCENT_COLOR, selectforeground=BG_COLOR,
            highlightthickness=0, relief="flat", activestyle="none",
            exportselection=False,
        )
        self.interlude_list.pack(side="left", fill="both", expand=True)
        self.interlude_list.bind("<FocusOut>", self._on_interlude_focus_out)

        # 插播列表选择变化时刷新按钮，移动模式下锁定选中项
        self.interlude_list.bind("<<ListboxSelect>>",
                                lambda e: self._on_interlude_select())

        # ---- 专辑封面（高度动态：与左栏上部底边对齐，V1.8.9；小屏缩放）----
        # V1.15.16：宽度 240 → 270（与右栏同宽，正方形封面不再被裁）
        cover_frame = tk.Frame(parent, bg=BG_COLOR,
                               height=self._cover_size, width=self._px(270))
        cover_frame.pack(side="bottom", fill="x", pady=(0, 8))
        cover_frame.pack_propagate(False)
        self.cover_frame = cover_frame   # 编辑器面板顶边界参照（其底边，V1.8.8）
        self.cover_label = tk.Label(
            cover_frame, bg=BG_COLOR, fg=FG_COLOR,
            text="专辑封面", font=self.list_font,
        )
        self.cover_label.pack(fill="both", expand=True)
        # 点击封面打开全窗口歌词浮层
        self.cover_label.bind("<Button-1>", self._open_lyric_overlay)

    # ==================================================================
    # 操作区（倍速 / 音高 / 音量 / 高级功能 / 选项区）
    #   V1.7.7 提取至 operation_panel.py（OperationPanel，自包含滚动容器），
    #   实例见 _build_ui 中的 self.op
    # ==================================================================

    # ==================================================================
    # 其他：实验性功能 / 开发者选项（V1.14.0）
    # ==================================================================

    def _sync_other_ui(self) -> None:
        """刷新「其他」区行显隐与按钮高亮（V1.14.0）。"""
        op = getattr(self, "op", None)
        if op is None:
            return
        try:
            op.sync_other_rows()
            op.refresh_other_buttons()
        except Exception:
            pass

    def _set_experimental(self, on: bool) -> None:
        """实验性功能开关（默认关；开启需警告确认；关闭时子项一并关为关）。"""
        on = bool(on)
        if on and not self.experimental_enabled:
            if self._dialog_open:
                return
            ans = self.show_dialog(
                "实验性功能",
                "启用实验性功能后，可以使用一些尚在测试阶段的功能，"
                "但可能不稳定或出现非预期的错误。\n\n确定要启用吗？",
                kind="warning",
                buttons=(("确定", "yes"), ("取消", "no")))
            if ans != "yes":
                self._sync_other_ui()
                return
        self.experimental_enabled = on
        if not on:
            # 关闭实验性功能：子项（自动翻译 / 自动字幕）一并关为关
            self.auto_translate_enabled = False
            self.auto_subtitle_enabled = False
            self._cancel_auto_translate()
        else:
            self._maybe_auto_translate()
        self._sync_other_ui()
        self._schedule_config_save()

    def _set_auto_translate(self, on: bool) -> None:
        """歌词自动翻译开关（默认关；开启需警告确认）。"""
        on = bool(on)
        if on and not self.auto_translate_enabled:
            if self._dialog_open:
                return
            ans = self.show_dialog(
                "歌词自动翻译",
                "启用歌词自动翻译后，将自动对无翻译的外语歌词进行翻译，"
                "此过程需要联网，会消耗数据流量，且翻译不一定契合原文意思。"
                "\n\n确定要启用吗？",
                kind="warning",
                buttons=(("确定", "yes"), ("取消", "no")))
            if ans != "yes":
                self._sync_other_ui()
                return
        self.auto_translate_enabled = on
        self._sync_other_ui()
        self._schedule_config_save()
        if on:
            self._maybe_auto_translate()
        else:
            self._cancel_auto_translate()

    def _set_translate_engine(self, engine: str) -> None:
        """设置翻译引擎（bing / bilibili，V1.14.0）。"""
        self.translate_engine = (engine if engine in tran.ENGINES
                                 else tran.DEFAULT_ENGINE)
        self._sync_other_ui()
        self._schedule_config_save()

    def _set_theme(self, name: str) -> None:
        """选择主题（V1.15.3）：只写配置，**重启后生效**。

        配色在模块导入时就被各 UI 模块捕获成常量，运行时无法安全地逐控件换色
        （约 430 处 `bg=`/`fg=`），因此按约定弹窗提示重启，不立即应用。

        V1.15.4：主题改为 `_internal/theme/*.json`，若所选主题**字段缺失/非法**
        则弹窗列出缺失内容并**拒绝保存**（下拉显示回退到当前主题）。
        """
        key = theme.resolve(name)
        missing = theme.missing_fields(key)
        if missing:
            try:
                self.op.set_theme_display(self.theme_name)
            except Exception:
                pass
            self.show_dialog(
                "主题文件不完整",
                f"主题「{theme.label(key)}」缺少或包含无效字段：\n"
                + theme.format_fields(missing)
                + f"\n\n请修正 {theme.path_of(key)}"
                " 后重启播放器。",
                kind="error")
            return
        if key == self.theme_name:
            return
        self.theme_name = key
        try:
            self.op.set_theme_display(key)
        except Exception:
            pass
        self._schedule_config_save()
        self.show_dialog(
            "更改主题",
            f"已选择主题「{theme.label(key)}」。\n"
            "配色在程序启动时加载，请重启播放器后生效。",
            kind="info")

    def _open_theme_picker(self) -> None:
        """打开主题选择界面（V1.15.6）：全窗口 Frame，确定后走 `_set_theme`。"""
        if getattr(self, "_dialog_open", False):
            return
        key = ThemePicker(self).open()
        if key:
            self._set_theme(key)

    def _set_anim_mode(self, mode: str) -> None:
        """设置动画档位（V1.15.8）：关闭 / 兼容 / 全开，立即生效并保存。"""
        m = utils.set_anim_mode(mode)
        changed = (m != getattr(self, "anim_mode", None))
        self.anim_mode = m
        try:
            self.op.refresh_anim_buttons()
        except Exception:
            pass
        if changed:
            self._schedule_config_save()

    def _apply_btn_skin_enabled(self, on: bool) -> bool:
        """应用按钮皮肤开关（V1.15.15；不写盘，供启动恢复/重置/切换共用）。

        立即生效（整个皮肤系统）：关闭→ `suspend_tree` 把现有控件还原成未贴图
        的普通样式；开启→ `resume_tree` 重新贴图（含新创建过的按钮）。
        返回开关状态是否发生变化。
        """
        on = bool(on)
        prev = bool(getattr(self, "btn_skin_enabled", True))
        self.btn_skin_enabled = on
        try:
            if btn_skin.is_enabled() != on:
                btn_skin.set_enabled(on)
                if on:
                    btn_skin.resume_tree(self.root)
                else:
                    btn_skin.suspend_tree(self.root)
        except Exception:
            pass
        try:
            self.op.refresh_btn_skin_buttons()
        except Exception:
            pass
        return on != prev

    def _set_btn_skin_enabled(self, on: bool) -> None:
        """按钮皮肤开关（V1.15.15：外观 → 动画下方）：立即生效 + 持久化。"""
        if self._apply_btn_skin_enabled(on):
            self._schedule_config_save()

    def _open_theme_dir(self) -> None:
        """在文件管理器中打开主题目录（V1.15.4）。"""
        path = theme.ensure_theme_dir()
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)          # type: ignore[attr-defined]
            else:
                import subprocess
                subprocess.Popen(["xdg-open", path])
        except Exception as exc:
            self.show_dialog("打开主题目录", f"无法打开：{path}\n{exc}",
                             kind="error")

    def _set_translate_parallel(self, n: int) -> None:
        """设置翻译并行度（1~10，默认 7；V1.14.3）。"""
        try:
            v = int(round(float(n)))
        except Exception:
            v = 7
        self.translate_parallel = max(1, min(10, v))
        self._schedule_config_save()

    def _set_auto_subtitle(self, on: bool) -> None:
        """自动字幕（听力辅助）开关（V1.14.3；开启需警告确认）。

        V1.14.7：已是目标开关状态时直接返回——否则再点一次「开」会重新
        启动一遍转写。
        V1.14.20：转写组件/模型缺失时，在警告确认之后再加一道**蓝色**确认
        （将下载约 1.21GB），取消则不启用。
        V1.14.22：开关打开后**立即**检查并后台预下载缺失资源（不等播放/无歌词）。
        """
        on = bool(on)
        if on == self.auto_subtitle_enabled:
            self._sync_other_ui()
            return
        if on and not self.auto_subtitle_enabled:
            if self._dialog_open:
                return
            ans = self.show_dialog(
                "自动字幕（听力辅助）",
                "启用自动字幕开关（听力辅助）后，将自动对无歌词文件的音频"
                "进行语音转写，此过程需要较大的内存占用，需要一定的处理时间，"
                "且不保证准确性。\n\n确定要启用吗？",
                kind="warning",
                buttons=(("确定", "yes"), ("取消", "no")))
            if ans != "yes":
                self._sync_other_ui()
                return
            if not self._confirm_download_extensions():
                self._sync_other_ui()
                return
        self.auto_subtitle_enabled = on
        self._sync_other_ui()
        self._schedule_config_save()
        if on:
            self._prefetch_subtitle_packages()   # V1.14.22：立即下载缺失资源
            self._maybe_auto_subtitle()
        else:
            self._cancel_prefetch_packages()     # V1.14.22：停止预下载
            self._cancel_auto_subtitle()

    def _confirm_download_extensions(self) -> bool:
        """转写组件/模型缺失时的二次确认（蓝色，V1.14.20）。

        仅当 `_internal/extensions` 里缺组件或模型时才弹；文案按**实际缺失项**
        组合（都缺时合计约 1.21GB）。返回 True 表示继续启用（缺什么会在后台
        自动下载），False 表示放弃启用。
        """
        try:
            import audio_to_text
            missing = audio_to_text.missing_packages()
        except Exception:
            return True                 # 拿不到信息就不拦
        if not missing:
            return True
        lines: list[str] = []
        total_gb = 0.0
        try:
            comp_gb = float(audio_to_text.COMPONENT_SIZE_GB)
            model_gb = float(audio_to_text.MODEL_SIZE_GB)
        except Exception:
            comp_gb, model_gb = 0.36, 1.5
        if "component" in missing:
            lines.append(f"· 转写程序包 audio_to_text.zip（约 {comp_gb:.1f}GB）")
            total_gb += comp_gb
        if "model" in missing:
            lines.append(f"· 语音模型包 modelscope.zip（约 {model_gb:.1f}GB）")
            total_gb += model_gb
        body = ("使用自动字幕需要先下载以下组件（只需下载一次，"
                "之后可离线使用）：\n\n"
                + "\n".join(lines)
                + f"\n\n共约 {total_gb:.1f}GB。下载在后台进行，"
                "期间可以继续播放。\n\n确定要现在下载吗？")
        ans = self.show_dialog(
            "下载转写组件", body, kind="info",
            buttons=(("确定下载", "yes"), ("取消", "no")))
        return ans == "yes"

    # ---------------- 转写资源预下载（V1.14.22）----------------

    def _prefetch_subtitle_packages(self, silent: bool = False) -> None:
        """检查并后台预下载转写资源（组件包 + 模型包）。

        - 用户手动开启自动字幕：前面已有蓝色确认弹窗；
        - 启动时从配置恢复为「已开启」：`silent=True`，缺资源则**静默**下载，
          失败只在状态栏提示（不弹窗、不阻塞启动）。
        **只下载，不启动 Worker、不加载模型**（不占内存）。
        """
        if not (self.experimental_enabled and self.auto_subtitle_enabled):
            return
        try:
            import audio_to_text
            missing = audio_to_text.missing_packages()
        except Exception:
            return
        if not missing:
            return
        worker = self._ensure_subtitle_worker()
        if worker is None:
            return
        self._stop_prefetch_poll()
        self._prefetch_gen += 1
        self._prefetch_silent = bool(silent)
        gen = self._prefetch_gen
        try:
            if not worker.ensure_download():
                return                  # 起线程失败/异常
        except Exception:
            return
        if "subtitle" not in self._tasks:
            self._set_task("subtitle", "正在下载转写资源…")
        self._prefetch_poll_id = self.root.after(
            SUBTITLE_POLL_MS, lambda: self._poll_prefetch(gen))

    def _stop_prefetch_poll(self) -> None:
        """停止预下载进度轮询（幂等）。"""
        pid = self._prefetch_poll_id
        self._prefetch_poll_id = None
        if pid is not None:
            try:
                self.root.after_cancel(pid)
            except Exception:
                pass

    def _cancel_prefetch_packages(self) -> None:
        """停止资源下载并收起任务框（关闭自动字幕时调用，V1.14.23）。"""
        self._stop_prefetch_poll()
        self._prefetch_gen += 1
        worker = getattr(self, "_subtitle_worker", None)
        if worker is not None:
            try:
                worker.cancel_download()
            except Exception:
                pass
        if not self._subtitle_path:     # 没有正在进行的转写 → 收起下载任务框
            self._clear_task("subtitle")

    def _poll_prefetch(self, gen: int) -> None:
        """轮询预下载进度（与转写轮询互斥：转写开始时会被停掉）。"""
        self._prefetch_poll_id = None
        if gen != self._prefetch_gen:
            return
        worker = getattr(self, "_subtitle_worker", None)
        if worker is None:
            return
        while True:
            msg = worker.poll()
            if msg is None:
                break
            kind, payload = msg
            if kind == "event":
                ek, etext, eprog = self._unpack_event(payload)
                self._set_task(
                    "subtitle", self._task_text_for_event(ek, etext, eprog))
            elif kind == "prepared":            # 资源已就绪
                self._clear_task("subtitle")
                self._hint_status("转写资源已就绪", kind="success")
                return
            elif kind == "error":
                self._clear_task("subtitle")
                self._hint_status(
                    str(payload),
                    kind="warning" if self._prefetch_silent else "error")
                return
            else:                               # 转写类消息：本轮询不管
                continue
        if not worker.pending():                # 下载/转写都结束了
            self._clear_task("subtitle")
            return
        self._prefetch_poll_id = self.root.after(
            SUBTITLE_POLL_MS, lambda: self._poll_prefetch(gen))

    def _set_dev_options(self, on: bool) -> None:
        """开发者选项开关（默认关、非持久化；关闭时重置：IPC 恢复 + 关控制台）。"""
        on = bool(on)
        if on and not self.dev_options_enabled:
            if self._dialog_open:
                return
            ans = self.show_dialog(
                "开发者选项",
                "开发者选项仅供开发测试使用，可能导致程序不稳定或出现"
                "非预期的错误。\n\n确定要启用吗？",
                kind="warning",
                buttons=(("确定", "yes"), ("取消", "no")))
            if ans != "yes":
                self._sync_other_ui()
                return
        self.dev_options_enabled = on
        if not on:
            if self._ipc_server is None:        # IPC 恢复开启
                self._set_ipc_enabled(True)
            console = getattr(self, "console", None)   # 关闭控制台窗口
            if console is not None:
                try:
                    if console.win.winfo_viewable():
                        console._hide()
                except tk.TclError:
                    pass
        self._sync_other_ui()

    def _toggle_console_with_warning(self) -> None:
        """打开控制台前警告确认（V1.14.0；已打开时直接切换为隐藏）。"""
        console = getattr(self, "console", None)
        if console is not None:
            self._toggle_console()
            return
        if self._dialog_open:
            return
        ans = self.show_dialog(
            "控制台",
            "启用控制台后，可以通过命令控制程序行为，也能对某些设置进行"
            "超出一定限度的修改，但可能导致程序不稳定或出现非预期的错误。"
            "\n\n确定要打开控制台吗？",
            kind="warning",
            buttons=(("确定", "yes"), ("取消", "no")))
        if ans == "yes":
            self._toggle_console()

    # ---------------- 歌词自动翻译（V1.14.0）----------------

    def _cancel_auto_translate(self) -> None:
        """作废进行中的自动翻译（世代 +1，队列清空，worker 自行退出）。"""
        self._trans_gen += 1
        with self._trans_lock:
            self._trans_queue.clear()
        self._trans_done_count = 0
        self._trans_total_count = 0
        self._trans_inflight = 0
        self._clear_task("translate")      # 任务框移除（V1.14.14）
        if getattr(self, "_busy_owner", "") == "translate":
            self._busy_status_text = ""
            self._busy_owner = ""
            if hasattr(self, "_prog_var"):
                self._refresh_idle_status()

    def _stem_translate_items(self) -> list[tuple[float, str]]:
        """构造自动翻译项（V1.14.1）：只取主干行，时间戳对齐「组首字」。

        逐字歌词每句由多行（逐字递增）组成，只翻译每组的**完整句**（
        `_build_lyric_stem` 保留的末行），并把时间戳换成组首行（上一主干行
        之后的第一行）的时间，使译文从第一字开始就显示。
        非逐字歌词时「组首行」即自身，行为不变。
        """
        if not self.lrc_lines:
            return []
        stem = self._build_lyric_stem(self.lrc_lines)
        items: list[tuple[float, str]] = []
        for gi, idx in enumerate(stem):
            text = (self.lrc_lines[idx][1] or "").strip()
            if not text:
                continue
            start = (stem[gi - 1] + 1) if gi > 0 else 0
            start = min(max(start, 0), idx)
            items.append((self.lrc_lines[start][0], text))
        return items

    def _maybe_auto_translate(self) -> None:
        """满足条件时把（尚未翻译的）主干行放进翻译队列（V1.14.16）。"""
        if not (self.experimental_enabled and self.auto_translate_enabled):
            return
        if not self.lrc_lines:
            return
        self._enqueue_translation(self._stem_translate_items())

    @staticmethod
    def _rotate_by_position(items, position: float):
        """（V1.14.13 引入，V1.14.14 已被 `utils.next_forward_index()` 取代，保留备用）

        把待处理项从当前播放位置所在行开始环形重排。
        """
        if not items or not position or position <= 0 or len(items) <= 1:
            return list(items)
        idx = 0
        for i, (ts, _text) in enumerate(items):
            if ts <= position:
                idx = i
            else:
                break
        return items[idx:] + items[:idx]

    def _enqueue_translation(self, items) -> None:
        """把需要翻译的行加入翻译队列，并确保 worker 在跑（V1.14.16）。

        - **逐行判定**：`tran.needs_translate()` —— 整句没有任何中文才翻译
          （日语里的汉字按需求不算中文）；纯中文句不提交，译文文本为空；
        - 已翻译过（`_trans_done_ts`）与队列中已有的行不重复加入；
        - 转写逐段完成时会用本方法把**该段**立刻排进队列（见
          `_append_subtitle_items`）。
        """
        if not (self.experimental_enabled and self.auto_translate_enabled):
            return
        if not items:
            return
        added = 0
        with self._trans_lock:
            # V1.14.23：**不再在新批次开始时归零计数**——逐段转写会不断追加行，
            # 若每段都归零，任务框会反复从 0/N 重来（分母/已完成都会跳变）。
            # 计数只在切歌 / 换歌词 / 取消翻译时清零。
            queued = {round(ts, 3) for ts, _text in self._trans_queue}
            for ts, text in items:
                key = round(float(ts), 3)
                if key in queued or key in self._trans_done_ts:
                    continue
                self._trans_total_count += 1        # 分母只增不减（V1.14.23）
                if not tran.needs_translate(text):
                    # 中文句（或仅数字/符号）：不提交翻译，但计入进度（V1.14.17）
                    self._trans_done_ts.add(key)
                    self._trans_done_count += 1
                    continue
                self._trans_queue.append((float(ts), str(text).strip()))
                queued.add(key)
                added += 1
        if not added:
            return
        self._ensure_trans_worker()

    def _ensure_trans_worker(self) -> None:
        """确保翻译 worker 在跑（队列非空而线程已退出时重新拉起）。"""
        th = self._trans_thread
        if th is not None and th.is_alive():
            self._update_translate_progress(self._trans_gen)
            return
        gen = self._trans_gen
        self._trans_thread = threading.Thread(
            target=self._trans_worker, args=(gen,), daemon=True)
        self._trans_thread.start()

    def _pop_trans_item(self):
        """按当前播放位置从队列取一行（往后最近；拖动后实时跟随，V1.14.14）。"""
        with self._trans_lock:
            if not self._trans_queue:
                return None
            try:
                pos = float(self._current_time() or 0.0)
            except Exception:
                pos = 0.0
            times = [ts for ts, _text in self._trans_queue]
            idx = utils.next_forward_index(
                set(range(len(times))), times, pos)
            item = self._trans_queue.pop(idx)
            self._trans_inflight += 1     # 取出去的行仍计入分母（V1.14.23）
            return item

    def _trans_queue_empty(self) -> bool:
        with self._trans_lock:
            return not self._trans_queue

    def _trans_worker(self, gen: int) -> None:
        """翻译 worker（后台线程）：并行拉取队列，边翻边落地（V1.14.16）。

        - 每次补并发槽前重新读播放位置 → 拖动进度条后立即从新位置继续；
        - 队列空即退出（后续 `_enqueue_translation()` 会重新拉起）。
        """
        from concurrent.futures import (ThreadPoolExecutor,
                                        FIRST_COMPLETED, wait)

        engine = self.translate_engine
        parallel = max(1, min(10, int(self.translate_parallel or 7)))
        pool = ThreadPoolExecutor(max_workers=parallel)
        running: dict = {}
        translated = 0
        try:
            while gen == self._trans_gen:
                while len(running) < parallel:
                    item = self._pop_trans_item()
                    if item is None:
                        break
                    ts, text = item
                    running[pool.submit(
                        tran.translate, text, engine=engine)] = ts
                if not running:
                    break                       # 队列空 → 退出
                finished, _ = wait(list(running), timeout=0.15,
                                   return_when=FIRST_COMPLETED)
                for fut in finished:
                    ts = running.pop(fut, None)
                    if ts is None:
                        continue
                    try:
                        ok, out = fut.result()
                    except Exception:
                        ok, out = False, ""
                    if ok:
                        translated += 1
                        try:
                            self.root.after(
                                0, lambda t=ts, o=out, g=gen:
                                self._apply_one_translation(t, o, g))
                        except Exception:
                            return
                    else:
                        # 失败行也收尾，否则进度永远差几行（V1.14.23）
                        try:
                            self.root.after(
                                0, lambda t=ts, g=gen:
                                self._trans_item_failed(t, g))
                        except Exception:
                            return
                    try:
                        self.root.after(
                            0, lambda g=gen: self._update_translate_progress(g))
                    except Exception:
                        return
        finally:
            pool.shutdown(wait=False)
        if gen == self._trans_gen:
            try:
                self.root.after(
                    0, lambda g=gen, n=translated:
                    self._finish_translate_batch(g, n))
            except Exception:
                pass

    # ---------------- 自动字幕（语音转写，V1.14.3）----------------

    def _cancel_auto_subtitle(self) -> None:
        """作废进行中的语音转写：世代 +1、终止子进程、移除任务框。

        V1.14.7：改为**真正终止子进程**；V1.14.14：进度改在底部任务框，
        取消即移除任务框（状态栏不再承载任务信息）。
        """
        self._subtitle_gen += 1
        self._stop_subtitle_poll()
        self._subtitle_path = ""
        self._subtitle_phase = ""
        self._subtitle_seg_text = ""
        self._subtitle_partial = []
        self._clear_task("subtitle")
        worker = getattr(self, "_subtitle_worker", None)
        if worker is not None:
            try:
                # 正在转写 → terminate（真正取消）；空闲 → 保留已加载模型的热进程
                # V1.14.23：cancel() 只作用于转写任务，不动资源下载
                worker.cancel()
            except Exception:
                pass
        if getattr(self, "_busy_owner", "") == "subtitle":
            self._busy_status_text = ""
            self._busy_owner = ""
            if hasattr(self, "_prog_var"):
                self._refresh_idle_status()
        # 转写取消了但资源还在下载 → 接一个下载轮询把进度继续显示出来（V1.14.23）
        self._ensure_download_poll()

    def _ensure_download_poll(self) -> None:
        """若还有资源在下载且当前没有轮询在跑，则启动下载轮询（V1.14.23）。"""
        worker = getattr(self, "_subtitle_worker", None)
        if worker is None:
            return
        try:
            if not worker.downloading():
                return
        except Exception:
            return
        if self._subtitle_poll_id is not None or self._prefetch_poll_id is not None:
            return
        self._prefetch_gen += 1
        gen = self._prefetch_gen
        self._prefetch_poll_id = self.root.after(
            SUBTITLE_POLL_MS, lambda: self._poll_prefetch(gen))

    def _ensure_subtitle_worker(self):
        """懒创建转写子进程句柄（模块本身很轻，不导入 funasr）。"""
        worker = getattr(self, "_subtitle_worker", None)
        if worker is not None:
            return worker
        try:
            import audio_to_text
            self._subtitle_worker = audio_to_text.SubtitleWorker()
        except Exception:
            self._subtitle_worker = None
        return self._subtitle_worker

    def _maybe_auto_subtitle(self) -> None:
        """满足条件时启动转写：实验性开 + 自动字幕开 + 无歌词文件。

        V1.14.7：同一音频本次运行已转写过 → 直接复用缓存结果（切歌回来、
        再次点「开」或重新播放都不再重转）；同一音频正在转写 → 不重复启动。
        """
        if not (self.experimental_enabled and self.auto_subtitle_enabled):
            return
        if not self.audio_path or self.lrc_path:
            return          # 已有歌词文件无需转写
        path = self.audio_path
        cached = self._subtitle_cache.get(path)
        if cached:
            self._apply_subtitle_items(cached)
            return
        if path == self._subtitle_path:
            return          # 该音频正在转写中
        self._start_auto_subtitle()

    def _start_auto_subtitle(self) -> None:
        """在**独立子进程**中转写（V1.14.7），主线程只轮询进度。

        子进程隔离后 funasr 不再与主进程抢 GIL/CPU 核心，播放中的音频不会
        撕裂；状态栏进度由 `_poll_subtitle_worker()` 驱动。
        V1.14.18：**取消内存检查/限制**（V1.14.10 引入的 3.5GB 门槛已移除）。
        """
        path = self.audio_path
        if not path:
            return
        self._cancel_auto_subtitle()      # 作废旧任务（空闲则保留热进程）
        self._stop_prefetch_poll()        # 预下载让位给真正的转写（V1.14.22）
        gen = self._subtitle_gen
        worker = self._ensure_subtitle_worker()
        try:
            start_at = float(self._current_time() or 0.0)
        except Exception:
            start_at = 0.0
        if worker is None or not worker.submit(path, start_at):
            self._hint_status("无法启动语音转写进程", kind="error")
            return
        self._subtitle_path = path
        self._subtitle_phase = "prepare"
        self._subtitle_partial = []
        self._subtitle_t0 = time.monotonic()
        self._subtitle_last_tick = 0.0
        self._set_task("subtitle", "语音转写　正在准备…")   # V1.14.14：任务框
        self._stop_subtitle_poll()
        self._subtitle_poll_id = self.root.after(
            SUBTITLE_POLL_MS, lambda: self._poll_subtitle_worker(gen))

    def _stop_subtitle_poll(self) -> None:
        """停止子进程消息轮询（幂等）。"""
        pid = getattr(self, "_subtitle_poll_id", None)
        self._subtitle_poll_id = None
        if pid is not None:
            try:
                self.root.after_cancel(pid)
            except Exception:
                pass

    def _poll_subtitle_worker(self, gen: int) -> None:
        """主线程：取子进程消息 → 更新状态栏（兼做「已用时长」节拍，V1.14.7）。"""
        self._subtitle_poll_id = None
        if gen != self._subtitle_gen:
            return
        worker = getattr(self, "_subtitle_worker", None)
        if worker is None:
            return
        # 持续把当前播放位置写给子进程：它在**模型加载完成后**重新读取，
        # 保证优先转写的确实在此刻正在播放的段（V1.14.11）
        try:
            if self.audio_path == self._subtitle_path:
                worker.set_position(self._current_time() or 0.0)
        except Exception:
            pass
        while True:
            msg = worker.poll()
            if msg is None:
                break
            kind, payload = msg
            if kind == "event":
                ek, etext, eprog = self._unpack_event(payload)
                self._on_subtitle_event(ek, etext, gen, eprog)
            elif kind == "prepared":                # 资源已就绪（等待中到来）
                continue
            elif kind == "partial":                 # 某段完成 → 立即显示（V1.14.9）
                self._append_subtitle_items(payload, gen)
            elif kind == "done":
                self._finish_auto_subtitle(payload, gen, "")
                return
            else:                              # error
                self._finish_auto_subtitle([], gen, str(payload))
                return
        # 资源下载中/进程启动中都没进程句柄（pending 为 True），
        # 此时不能按「进程已退出」处理（V1.14.20 / V1.14.23）
        if not worker.alive() and not worker.pending():
            self._finish_auto_subtitle([], gen, "转写进程异常退出")
            return
        self._tick_subtitle_elapsed(gen)
        self._subtitle_poll_id = self.root.after(
            SUBTITLE_POLL_MS, lambda: self._poll_subtitle_worker(gen))

    def _on_subtitle_event(self, kind: str, text: str, gen: int,
                           progress=None) -> None:
        """主线程：处理子进程上报的进度事件（V1.14.7 / V1.14.8）。

        V1.14.21：`progress`（0~1）不再为 None 时，在任务框文字后面拼一条
        文字进度条（与状态栏扫描进度同一风格：`▓▓▓░░░ 45%`）。
        """
        if gen != self._subtitle_gen:
            return
        if kind == "transcribe":
            # 进入转写阶段：状态栏改为显示（段进度 +）已用时长
            if self._subtitle_phase != "transcribe":
                self._subtitle_phase = "transcribe"
                self._subtitle_last_tick = 0.0     # 立刻刷新一次
            return
        if kind == "progress":                     # 分段进度 "k/N"
            self._subtitle_seg_text = text
            self._subtitle_phase = "transcribe"
            self._subtitle_last_tick = 0.0
            return
        if not text:
            return
        self._set_task("subtitle",
                       self._task_text_for_event(kind, text, progress))

    @staticmethod
    def _unpack_event(payload):
        """事件负载 → `(kind, text, progress)`，兼容旧的两元素元组（V1.14.21/22）。"""
        ek = payload[0] if len(payload) > 0 else ""
        etext = payload[1] if len(payload) > 1 else ""
        eprog = payload[2] if len(payload) > 2 else None
        try:
            eprog = None if eprog is None else float(eprog)
        except Exception:
            eprog = None
        return ek, etext, eprog

    def _task_text_for_event(self, kind: str, text: str,
                             progress=None) -> str:
        """事件 → 任务框文字（下载阶段不带前缀并附文字进度条，V1.14.21）。"""
        if kind == "download" and progress is not None:
            pct = max(0.0, min(1.0, float(progress))) * 100.0
            # 任务框可用宽度约 322px（操作栏 340 - 内边距）；8 格刚好不溢出
            text = f"{text} {make_progress_bar(pct, 8)}"
        # 下载阶段不显示「语音转写」前缀（把宽度留给进度条）
        prefix = "" if kind == "download" else "语音转写　"
        return f"{prefix}{text}"

    def _tick_subtitle_elapsed(self, gen: int) -> None:
        """任务框显示「语音转写　第 k/N 段 · 已用 mm:ss」（V1.14.7 / V1.14.14）。

        段号来自 V1.14.8 的真实分段；有段号时一并显示。
        """
        if gen != self._subtitle_gen or self._subtitle_phase != "transcribe":
            return
        now = time.monotonic()
        if now - self._subtitle_last_tick < SUBTITLE_TICK_SEC:
            return
        self._subtitle_last_tick = now
        used = format_time(now - self._subtitle_t0)
        if self._subtitle_seg_text:
            text = f"语音转写　第 {self._subtitle_seg_text} 段 · 已用 {used}"
        else:
            text = f"语音转写　已用 {used}"
        self._set_task("subtitle", text)

    def _force_busy_status(self, text: str, owner: str) -> None:
        """直接写入状态栏任务进度（V1.14.6；V1.14.14 起转写/翻译已改用任务框，本方法备用）。

        进度需要持续刷新，不能因为「提示优先」而停止更新；提示会在下一次
        `_hint_status` 时重新插入，结束后仍回到本进度。
        """
        self._busy_status_text = text
        self._busy_owner = owner
        if self._status_hint_timer is not None:
            try:
                self.root.after_cancel(self._status_hint_timer)
            except Exception:
                pass
            self._status_hint_timer = None
        try:
            self._prog_var.set(text)
        except Exception:
            pass

    def _append_subtitle_items(self, items, gen: int) -> None:
        """某一段转写完成 → 立即追加并刷新歌词显示（V1.14.9）。

        不必等全部段转写完；用户能先看到已转出部分的字幕。
        """
        if gen != self._subtitle_gen or not items:
            return
        if self.audio_path != self._subtitle_path:
            return
        self._subtitle_partial.extend(items)
        self._subtitle_partial.sort(key=lambda x: x[0])
        if self.lrc_path:          # 期间加载了真实歌词文件 → 不覆盖
            return
        self.lrc_lines = [(float(t), str(txt)) for t, txt in self._subtitle_partial]
        self.lrc_times = [t for t, _ in self.lrc_lines]
        self.current_lrc_index = -1
        self._cur_trans_is_placeholder = False
        self._refresh_lyric_display()
        self._sync_lyrics(self._current_time())
        self._update_info()
        # 本段转写完 → **立刻**把该段需要翻译的行加入翻译队列（V1.14.16）
        self._enqueue_translation(items)

    def _finish_auto_subtitle(self, items, gen: int, err: str) -> None:
        """转写结束（主线程）：成功则把结果作为歌词时间轴显示并缓存。"""
        if gen != self._subtitle_gen:
            return
        path = self._subtitle_path
        self._subtitle_path = ""
        self._subtitle_phase = ""
        self._subtitle_seg_text = ""
        self._subtitle_partial = []
        self._stop_subtitle_poll()
        self._clear_task("subtitle")      # 任务框移除（V1.14.14）
        self._busy_status_text = ""
        self._busy_owner = ""
        if err:
            self._hint_status(f"语音转写失败：{err}", kind="error")
            return
        if not items:
            self._hint_status("语音转写未获得内容", kind="warning")
            return
        if path:
            # 本次运行内缓存：切回该曲 / 重复播放不再重新转写（V1.14.7）
            self._subtitle_cache[path] = list(items)
        self._apply_subtitle_items(items)
        self._hint_status(
            f"自动字幕已生成（{len(self.lrc_lines)} 段）", kind="success")

    def _apply_subtitle_items(self, items) -> None:
        """把转写（或缓存）结果作为歌词时间轴显示（仅内存，不写文件）。"""
        self.lrc_lines = [(float(t), str(txt)) for t, txt in items]
        self.lrc_times = [t for t, _ in self.lrc_lines]
        self.lrc_trans_lines = []
        self.lrc_trans_times = []
        self._cur_trans_text = ""
        self._cur_trans_is_placeholder = False
        self.current_lrc_index = -1
        self.lrc_path = None          # 字幕无对应歌词文件
        # 转写期间可能仍处于占位歌词状态：直接刷新显示与当前歌词同步
        self._refresh_lyric_display()
        self._sync_lyrics(self._current_time())
        self._update_info()
        self._maybe_auto_translate()

    def _set_busy_status(self, text: str, owner: str = "") -> None:
        """设置状态栏常驻状态文本（V1.14.2；V1.14.14 起转写/翻译改用任务框，本方法备用）。

        供后台任务（自动翻译 / 自动字幕）显示进度；`owner` 用于区分任务，
        取消任务时只清自己的忙时状态（V1.14.6）。
        提示正在显示时不抢占（提示 2.5s 后由 `_clear_status_hint` 恢复本进度）。
        """
        self._busy_status_text = text
        self._busy_owner = owner
        if self._status_hint_timer is not None:
            return          # 临时提示优先展示，结束后自动回到任务进度
        try:
            self._prog_var.set(text)
        except Exception:
            pass

    def _update_translate_progress(self, gen: int) -> None:
        """更新翻译进度任务框（主线程，V1.14.14 / V1.14.16 增量队列）。

        V1.14.23：分母改为**已入队总行数**（只增不减，含翻译中与跳过的行）——
        旧实现用「已完成 + 队列剩余」，正在并发翻译的若干行两边都没算，
        分母忽大忽小（实测出现 4/41 → 13/40 这种倒退），无法阅读。
        """
        if gen != self._trans_gen:
            return
        done = self._trans_done_count
        total = self._trans_total_count
        if total <= 0:
            return
        if done < total:
            text = f"歌词翻译　{done}/{total}"
        else:
            text = f"歌词翻译　已完成 {total} 行"
        self._set_task("translate", text)

    def _apply_one_translation(self, ts: float, text: str, gen: int) -> None:
        """单行译文落地（主线程）：追加进翻译轴并刷新显示（V1.14.16）。"""
        if gen != self._trans_gen:
            return
        self._trans_inflight = max(0, self._trans_inflight - 1)
        self._trans_done_ts.add(round(float(ts), 3))
        self._trans_done_count += 1
        self.lrc_trans_lines.append((float(ts), str(text)))
        self.lrc_trans_lines.sort(key=lambda x: x[0])
        self.lrc_trans_times = [t for t, _ in self.lrc_trans_lines]
        # 强制刷新缓存（用哨兵而非 None，避免其他处 .strip() 抛错）
        self._cur_trans_text = "\x00"
        self._cur_trans_is_placeholder = None
        self._sync_translation(self._current_time())

    def _trans_item_failed(self, ts: float, gen: int) -> None:
        """某行翻译失败：也从统计里收尾（否则进度永远差几行，V1.14.23）。"""
        if gen != self._trans_gen:
            return
        self._trans_inflight = max(0, self._trans_inflight - 1)
        self._trans_done_ts.add(round(float(ts), 3))   # 不重复入队重试
        self._trans_done_count += 1

    def _finish_translate_batch(self, gen: int, translated: int) -> None:
        """翻译批次结束（主线程，V1.14.16）。

        队列可能因为「转写又送来一段」而重新有内容 → 重新拉起 worker；
        否则移除任务框；只有在**转写不在进行中**时才弹完成提示
        （逐段翻译不逐段弹窗）。
        """
        if gen != self._trans_gen:
            return
        if not self._trans_queue_empty():
            self._ensure_trans_worker()
            return
        self._clear_task("translate")
        # 完成提示与进度同一口径：已入队总行数（含跳过/失败行）；
        # 计数**不清零**——逐段翻译下批次之间要保持累计（V1.14.23）
        n = self._trans_total_count
        self._busy_status_text = ""
        self._busy_owner = ""
        if translated <= 0:
            return
        if self._subtitle_path:
            return          # 转写仍在进行：静默逐段翻译
        self._hint_status(f"歌词自动翻译完成（{n} 行）", kind="success")

    def _toggle_console(self) -> None:
        """打开/关闭控制台窗口。"""
        if getattr(self, "console", None) is not None:
            self.console.toggle()

    def _open_lyric_editor(self) -> None:
        """打开歌词编辑器（懒创建；面板叠加在歌曲选择区之上）。"""
        self._ensure_bottom_shown()   # 确保歌曲选择区已显示（编辑器叠加其内）
        editor = getattr(self, "lyric_editor", None)
        if editor is None:
            editor = LyricEditor(self, self._outer)
            self.lyric_editor = editor
        editor.show()

    # ==================================================================
    # 专辑封面
    # ==================================================================

    def _update_cover(self, path: str | None) -> None:
        """根据当前播放的音频文件更新专辑封面。"""
        if not path:
            self._show_default_cover()
            self._refresh_overlay_header()
            return
        data = extract_cover_art(path)
        photo = cover_to_tk_image(data, self._cover_size) if data else None
        if photo:
            self._cover_photo = photo
            self.cover_label.config(image=photo, text="")
        else:
            self._show_default_cover()
        self._refresh_overlay_header()

    def _align_cover(self) -> None:
        """把封面高度对齐到左栏上部底边（V1.8.9）。

        对齐线优先取歌曲选择区（bottom_frame）实际顶边（已显示时最准）；
        未显示时按「进度条底边 + 间距（4 + 6，与两处 pack pady 一致）」估算。
        封面尺寸变化时按新尺寸重渲染当前封面（幂等）。
        """
        try:
            self.root.update_idletasks()   # 先完成布局再测量（V1.8.8 经验）
        except tk.TclError:
            return
        try:
            if (self.bottom_frame.winfo_manager()
                    and self.bottom_frame.winfo_height() > 0):
                y = self.bottom_frame.winfo_y()
            else:
                pr = self._progress_row
                y = (pr.winfo_y() + pr.winfo_height()
                     + self._px(4) + self._px(6))
        except (AttributeError, tk.TclError):
            return
        if y <= 0:
            return
        # V1.15.16：封面为正方形，边长不能超过中间栏实际宽度（极端字体/缩放下防裁切）
        try:
            mid_w = self.cover_frame.winfo_width()
        except (AttributeError, tk.TclError):
            mid_w = 0
        if mid_w > 1 and y > mid_w:
            y = mid_w
        if y == self._cover_size:
            return
        self._cover_size = y
        try:
            self.cover_frame.config(height=y)
        except (AttributeError, tk.TclError):
            return
        if self.audio_path:
            editor = getattr(self, "lyric_editor", None)
            if editor is not None and editor.visible:
                editor._place_panel()   # 封面底边变化 → 编辑器面板跟随
            self._update_cover(self.audio_path)

    def _show_default_cover(self) -> None:
        """显示默认封面占位。"""
        self._cover_photo = None
        self.cover_label.config(image="", text="无封面")

    # ==================================================================
    # 插播列表操作
    # ==================================================================

    def _refresh_il_buttons(self) -> None:
        """根据插播列表选中状态和移动模式刷新按钮文字与命令。"""
        # 先重置清除按钮状态（模式切换时恢复）
        self._reset_clear_button()

        if self._il_move_mode:
            self._btn_a.config(text="确认", command=self._il_move_confirm)
            self._btn_b.config(text="上移", command=self._il_move_up)
            self._btn_c.config(text="下移", command=self._il_move_down)
            for b in (self._btn_a, self._btn_b, self._btn_c):
                b.config(state="normal")
            return

        sel = self.interlude_list.curselection()
        if sel:
            self._btn_a.config(text="插入到插播", command=self._interlude_insert)
            self._btn_b.config(text="从插播移除", command=self._interlude_remove)
            self._btn_c.config(text="移动位置", command=self._il_enter_move_mode)
        else:
            self._btn_a.config(text="播放此首", command=self._play_viewed_song)
            self._btn_b.config(text="添加到插播", command=self._interlude_add)
            self._btn_c.config(text="清除插播", command=self._il_clear_confirm)
        # 未加载任何文件/文件夹时禁用歌曲相关按钮，否则全部启用
        loaded = self.audio_path is not None or bool(self.audio_items)
        for b in (self._btn_a, self._btn_b, self._btn_c):
            b.config(state="normal" if loaded else "disabled")
        # 歌词编辑期间「播放此首」一并禁用（防止编辑时切歌，V1.8.5）
        if self._play_mode_locked and self._btn_a.cget("text") == "播放此首":
            self._btn_a.config(state="disabled")

    def _reset_clear_button(self) -> None:
        """将清除按钮恢复为默认状态。"""
        if self._clear_confirm_timer:
            self.root.after_cancel(self._clear_confirm_timer)
            self._clear_confirm_timer = None
        self._clear_confirm_active = False
        self._btn_c.config(text="清除插播", fg=FG_COLOR,
                          font=self.button_font, width=7,
                          command=self._il_clear_confirm)

    # ---- 插播基本操作 ----

    def _refresh_interlude_list(self) -> None:
        """刷新插播列表显示，并保持原滚动位置不变。"""
        try:
            yv_top, yv_bottom = self.interlude_list.yview()
        except tk.TclError:
            yv_top, yv_bottom = None, None

        self.interlude_list.delete(0, "end")
        for item in self.interlude_items:
            name = os.path.basename(item.get("path") or "")
            self.interlude_list.insert("end", name)

        # 恢复滚动位置（仅当之前有内容且当前列表非空）
        if yv_top is not None and self.interlude_items:
            self.interlude_list.yview_moveto(yv_top)

        self._update_interlude_label()
        self._refresh_status_bar()

    def _update_interlude_label(self) -> None:
        """插播列表标题固定为「插播列表」（总时长已移至状态栏，V1.8.8）。"""
        label = getattr(self, "_il_label", None)
        if label is None:
            return
        label.config(text="插播列表")

    def _on_interlude_select(self) -> None:
        """插播列表选择变化：移动模式下锁定选中项，否则刷新按钮。"""
        if self._il_move_mode and self._move_locked_index is not None:
            # 移动模式下强制选中锁定项，禁止点击其他歌曲
            self.interlude_list.selection_clear(0, "end")
            self.interlude_list.selection_set(self._move_locked_index)
        self._refresh_il_buttons()

    def _on_interlude_focus_out(self, _event: tk.Event) -> None:
        """插播列表失焦后清空选择（移动模式下不处理）。"""
        if self._il_move_mode:
            return
        self.interlude_list.selection_clear(0, "end")
        self._refresh_il_buttons()

    def _interlude_add(self) -> None:
        """将当前查看的歌曲添加到插播列表末尾。"""
        if self.viewed_song_index is None:
            return
        if self.viewed_song_index < 0 or self.viewed_song_index >= len(self.audio_items):
            return
        item = dict(self.audio_items[self.viewed_song_index])
        self.interlude_items.append(item)
        self._refresh_interlude_list()

    def _interlude_insert(self) -> None:
        """将当前查看的歌曲插入到插播列表选中位置之前。"""
        if self.viewed_song_index is None:
            return
        if self.viewed_song_index < 0 or self.viewed_song_index >= len(self.audio_items):
            return
        sel = self.interlude_list.curselection()
        pos = sel[0] if sel else len(self.interlude_items)
        item = dict(self.audio_items[self.viewed_song_index])
        self.interlude_items.insert(pos, item)
        self._refresh_interlude_list()
        self._refresh_il_buttons()

    def _interlude_remove(self) -> None:
        """移除插播列表中选中的条目（无确认弹窗）。"""
        sel = self.interlude_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self.interlude_items):
            del self.interlude_items[idx]
            self._refresh_interlude_list()
            self._refresh_il_buttons()

    # ---- 清除插播队列（二次确认）----

    def _il_clear_confirm(self) -> None:
        """清除插播队列：点击→亮红确认，再点击→清除，3秒自动恢复。"""
        if self._clear_confirm_active:
            self.interlude_items.clear()
            self._refresh_interlude_list()
            self._reset_clear_button()
            self._refresh_il_buttons()
            return
        self._clear_confirm_active = True
        self._btn_c.config(text="确定？再点", fg=DANGER_FG,
                          font=self.button_font, width=7,
                          command=self._il_clear_confirm)
        self._clear_confirm_timer = self.root.after(
            3000, self._reset_clear_button)

    # ---- 移动模式 ----

    def _il_enter_move_mode(self) -> None:
        """进入移动模式：锁定当前选中项，禁用失焦清除。"""
        sel = self.interlude_list.curselection()
        if not sel:
            return
        self._il_move_mode = True
        self._move_locked_index = sel[0]
        self._reset_clear_button()
        self._refresh_il_buttons()

    def _il_move_confirm(self) -> None:
        """确认移动，退出移动模式，恢复失焦清除。"""
        self._il_move_mode = False
        self._move_locked_index = None
        self.interlude_list.selection_clear(0, "end")
        self._refresh_il_buttons()

    def _il_move_up(self) -> None:
        """移动模式下将锁定项上移。"""
        if self._move_locked_index is None or self._move_locked_index <= 0:
            return
        items = self.interlude_items
        idx = self._move_locked_index
        items[idx], items[idx - 1] = items[idx - 1], items[idx]
        self._move_locked_index = idx - 1
        self._refresh_interlude_list()
        self.interlude_list.selection_set(self._move_locked_index)
        self._ensure_interlude_visible(self._move_locked_index)

    def _il_move_down(self) -> None:
        """移动模式下将锁定项下移。"""
        if (self._move_locked_index is None
                or self._move_locked_index >= len(self.interlude_items) - 1):
            return
        items = self.interlude_items
        idx = self._move_locked_index
        items[idx], items[idx + 1] = items[idx + 1], items[idx]
        self._move_locked_index = idx + 1
        self._refresh_interlude_list()
        self.interlude_list.selection_set(self._move_locked_index)
        self._ensure_interlude_visible(self._move_locked_index)

    def _ensure_interlude_visible(self, index: int) -> None:
        """仅当目标项不可见或部分可见时，以最小幅度滚动使其完全可见；已可见则不动。"""
        if not self.interlude_items or index < 0 or index >= len(self.interlude_items):
            return

        lb = self.interlude_list
        try:
            list_height = lb.winfo_height()
            if list_height <= 0:
                return
            yv_top, yv_bottom = lb.yview()
        except tk.TclError:
            return

        visible_ratio = max(yv_bottom - yv_top, 0.0001)
        total_height = list_height / visible_ratio

        # 内容没有超出视口，无需滚动
        if total_height <= list_height:
            return

        # 尝试直接获取目标项的像素位置（相对 Listbox 窗口）
        try:
            bbox = lb.bbox(index)
        except tk.TclError:
            bbox = None

        if bbox:
            _x, item_top, _w, item_h = bbox
            item_bottom = item_top + item_h
        else:
            # bbox 不可用：目标项完全不可见，按均匀行高估算
            row_height = total_height / len(self.interlude_items)
            item_top = index * row_height - yv_top * total_height
            item_bottom = item_top + row_height

        # 已经完整可见，不滚动
        if item_top >= 0 and item_bottom <= list_height:
            return

        # 计算需要滚动的比例（正数向下，负数向上）
        if item_top < 0:
            # 目标项顶部被遮住：向上滚动使其顶部贴住视口顶部
            delta_fraction = item_top / total_height
        else:
            # 目标项底部超出：向下滚动使其底部贴住视口底部
            delta_fraction = (item_bottom - list_height) / total_height

        new_top_fraction = yv_top + delta_fraction

        # 钳制在合法范围
        new_top_fraction = max(0.0, min(1.0 - visible_ratio, new_top_fraction))

        # 忽略极小的浮点变化
        if abs(new_top_fraction - yv_top) < 0.0001:
            return

        try:
            lb.yview_moveto(new_top_fraction)
        except tk.TclError:
            pass

    # ==================================================================
    # 音频控件状态
    # ==================================================================

    def _on_heavy_modules_ready(self) -> None:
        """重量级模块后台预热完成回调（主线程）：探测音频后端并刷新 UI。"""
        self.engine.probe()
        if not self.engine.ready:
            self._disable_audio_controls()
            if not self._backend_warned:
                self._backend_warned = True
                self.show_dialog(
                    "音频后端", "音频后端不可用（需 sounddevice）。",
                    kind="warning")
        elif self.engine.backend != "sounddevice":
            self._disable_op_controls()
        self._audio_var.set(self._read_audio_info())
        self.op.update_vol_preview()
        self._update_controls_state()

        # 预热完成：刷新状态栏显示（扫描进行中则不覆盖「解析中」），
        # 并重试此前因引擎未就绪而挂起的待播文件（V1.9.2）
        self._preheat_done = True
        if not self._scanning_paths:
            self._refresh_idle_status()
        pending = self._pending_play_file
        if pending and self.engine.ready:
            self._pending_play_file = None
            if self._load_audio_file(pending):
                self._auto_load_lrc(pending)
                self._play()

    def _disable_audio_controls(self) -> None:
        """音频后端不可用时禁用相关按钮。"""
        for btn in (self.play_pause_btn, self.stop_btn):
            btn.config(state="disabled")

    def _disable_op_controls(self) -> None:
        """非 sounddevice 后端时禁用倍速/保音高/音高/平衡/增益控件（音量保留）。"""
        for w in (self.op.speed_scale, *self.op.pitch_fix_btns.values(),
                  self.op.pitch_scale,
                  self.op.balance_scale, self.op.gain_scale):
            try:
                w.config(state="disabled")
            except Exception:
                pass

    def _update_controls_state(self) -> None:
        """根据是否已加载文件/文件夹统一启用/禁用播放相关控件。

        加载任何文件或扫描任何文件夹后，除 sounddevice 专属控件（非 sounddevice 后端禁用）外全部启用；
        完全未加载时（刚启动）全部禁用。
        """
        loaded = self.audio_path is not None or bool(self.audio_items)
        state = "normal" if loaded else "disabled"

        for w in (self.play_pause_btn, self.stop_btn,
                  self.back_10s_btn, self.forward_10s_btn,
                  self.seek_scale):
            w.config(state=state)

        # 上一曲/下一曲：歌词编辑期间一并禁用（防止编辑时切歌，V1.8.5）
        track_state = "disabled" if self._play_mode_locked else state
        for w in (self.prev_btn, self.next_btn):
            w.config(state=track_state)

        # 倍速/保音高/音高/平衡/增益：仅 sounddevice 后端可用
        op_widgets = (self.op.speed_scale, *self.op.pitch_fix_btns.values(),
                      self.op.pitch_scale, self.op.balance_scale,
                      self.op.gain_scale)
        if self.engine.backend == "sounddevice":
            for w in op_widgets:
                try:
                    w.config(state=state)
                except Exception:
                    pass
        else:
            for w in op_widgets:
                try:
                    w.config(state="disabled")
                except Exception:
                    pass

        # 右栏按钮状态由 _refresh_il_buttons 维护
        self._refresh_il_buttons()

    # ==================================================================
    # 状态栏更新
    # ==================================================================

    def _read_audio_info(self) -> str:
        """读取当前音频输出设备名称/参数信息。"""
        if self.engine.backend == "pending":
            return "音频: 检测中…"     # 延迟探测（V1.9.0）：预热完成后刷新
        if not self.engine.ready:
            return "音频: 未就绪"
        if self.engine.backend == "sounddevice":
            try:
                import sounddevice as sd
                dev = sd.query_devices(kind="output")
                name = str(dev.get("name", "")).strip()
                if name:
                    return f"音频: {name}"
                sr = int(dev.get("default_samplerate", 0) or 0)
                ch = int(dev.get("max_output_channels", 2) or 2)
                ch_name = {1: "Mono", 2: "Stereo"}.get(ch, f"{ch}ch")
                return f"音频: {sr}Hz {ch_name}" if sr > 0 else "音频: 就绪"
            except Exception:
                return "音频: 就绪"
        return "音频: 就绪"

    def _refresh_status_bar(self) -> None:
        """刷新状态栏所有字段（主线程安全）。"""
        # 状态栏可能在 UI 构建中途被调用（_refresh_song_list），此时控件尚未创建
        if not hasattr(self, "_liststat_var") or not hasattr(self, "_ilst_var"):
            return
        # 歌曲统计（仅当前选中文件夹）
        if self.audio_items:
            total = len(self.audio_items)
            cur = (self.current_song_index or 0) + 1 if self.current_song_index is not None else 0
            self._liststat_var.set(f"共{total}首" + (f" 第{cur}首" if cur else ""))
        else:
            self._liststat_var.set("共 0 首")

        # 插播统计（含全部插播总时长，V1.8.8 由列表标题移入状态栏）
        n = len(self.interlude_items)
        if n:
            total = sum(
                d for d in (it.get("duration") for it in self.interlude_items)
                if isinstance(d, (int, float))
            )
            self._ilst_var.set(f"插播: {n}首 ({format_hms(total)})")
        else:
            self._ilst_var.set("插播: 0")

    def _set_scan_progress(self, done: int, total: int) -> None:
        """更新扫描进度（主线程安全）。"""
        pct = done / total * 100 if total > 0 else 0
        bar = make_progress_bar(pct)
        self._prog_var.set(f"解析中 {bar}")

    def _set_status_ready(self) -> None:
        """设置状态为就绪。"""
        self._prog_var.set("就绪")
        self._refresh_status_bar()

    def _refresh_idle_status(self) -> None:
        """刷新空闲态状态显示（V1.9.2）。

        预热未完成 → 「正在初始化…」；预热完成但音频后端失败 →
        「音频后端不可用」；否则 → 「就绪」。扫描进行中不调用本方法
        （「解析中」优先）；由扫描结束（`_on_scan_finished`）与预热完成
        回调（`_on_heavy_modules_ready`）触发。
        V1.14.2：存在后台任务常驻状态（如自动翻译进度）时优先显示它。
        """
        if getattr(self, "_busy_status_text", ""):
            self._prog_var.set(self._busy_status_text)
            self._refresh_status_bar()
            return
        if not self._preheat_done:
            self._prog_var.set(INIT_STATUS_TEXT)
        elif not self.engine.ready:
            self._prog_var.set("音频后端不可用")
        else:
            self._prog_var.set("就绪")
        self._refresh_status_bar()

    def _on_scan_finished(self, folder: str) -> None:
        """主线程：登记某文件夹扫描结束；全部扫描结束则置状态为就绪。"""
        if folder:
            self._scanning_paths.discard(
                os.path.normcase(os.path.abspath(folder)))
        if not self._scanning_paths:
            self._refresh_idle_status()

    # ==================================================================
    # 歌曲列表
    # ==================================================================




    def _start_folder_scan(self, index: int) -> None:
        """启动 folder_tabs[index] 的后台扫描。

        per-folder 世代（self._folder_scan_gen[path]），允许多个文件夹并发扫描；
        文件夹被删除时其世代条目移除，进行中的扫描自动退出。
        """
        if index < 0 or index >= len(self.folder_tabs):
            return
        tab = self.folder_tabs[index]
        folder = tab.get("path")
        if not folder:
            return
        tab["status"] = "loading"
        gen = self._folder_scan_gen.get(folder, 0) + 1
        self._folder_scan_gen[folder] = gen
        self._scanning_paths.add(os.path.normcase(os.path.abspath(folder)))

        # 若该文件夹是当前选中：右侧歌曲列表显示扫描占位
        if index == self.active_folder_index:
            self.audio_items = []
            self.current_song_index = None
            self.viewed_song_index = None
            self.song_list.selection_clear(0, "end")
            self.song_list.delete(0, "end")
            self.song_list.insert("end", "正在扫描文件夹...")
            self._clear_song_info()
            self._update_controls_state()
            self._prog_var.set(
                f"正在扫描文件夹... {os.path.basename(folder)}")

        threading.Thread(
            target=self._scan_thread, args=(folder, gen), daemon=True
        ).start()

    def _scan_thread(self, folder: str, generation: int) -> None:
        """后台扫描线程包装：无论正常/过期退出，都在主线程登记该文件夹扫描结束。"""
        try:
            self._scan_thread_impl(folder, generation)
        finally:
            try:
                self.root.after(
                    0, lambda f=folder: self._on_scan_finished(f))
            except Exception:
                pass

    def _scan_thread_impl(self, folder: str, generation: int) -> None:
        """后台扫描线程：先枚举音频路径，再读元数据；per-folder 世代过期则退出。"""
        # 阶段一：枚举音频文件路径
        audio_paths: list[str] = []
        try:
            for root_dir, _, files in os.walk(folder):
                if self._folder_scan_gen.get(folder) != generation:
                    return
                for name in files:
                    if self._folder_scan_gen.get(folder) != generation:
                        return
                    if os.path.splitext(name)[1].lower() not in AUDIO_EXTENSIONS:
                        continue
                    audio_paths.append(os.path.join(root_dir, name))
                    if len(audio_paths) % 50 == 0:
                        n = len(audio_paths)
                        self.root.after(
                            0, lambda c=n: self._prog_var.set(f"正在扫描... {c} 个"))
        except Exception:
            pass
        if self._folder_scan_gen.get(folder) != generation:
            return
        total = len(audio_paths)

        # 阶段二：读元数据 + 匹配 LRC，实时进度
        items: list[dict[str, str | int | None]] = []
        for i, path in enumerate(audio_paths):
            if self._folder_scan_gen.get(folder) != generation:
                return
            lrc_path = self._find_lrc_for_audio(path)
            track_number, album_name, artist_name = self._get_metadata(path)
            rel = os.path.relpath(path, folder)
            items.append({
                "path": path,
                "lrc": lrc_path,
                "display": rel,
                "track": track_number,
                "album": album_name,
                "artist": artist_name,
                "duration": None,
            })
            if (i + 1) % 5 == 0 or i + 1 == total:
                done, tot = i + 1, total
                self.root.after(
                    0, lambda d=done, t=tot: self._set_scan_progress(d, t))

        if self._folder_scan_gen.get(folder) != generation:
            return
        items.sort(key=self._song_sort_key)
        self.root.after(
            0, lambda: self._apply_folder_scan(folder, items, generation))

    def _apply_folder_scan(self, folder: str, items: list,
                           generation: int) -> None:
        """主线程：把某文件夹扫描结果写入对应 tab（缓存）；若为当前选中则刷新列表。"""
        if self._folder_scan_gen.get(folder) != generation:
            return
        # 按 path 定位 tab（删除后索引会变，不能直接用传入索引）
        key = os.path.normcase(os.path.abspath(folder))
        tab_index = None
        for i, tab in enumerate(self.folder_tabs):
            if os.path.normcase(os.path.abspath(
                    tab.get("path") or "")) == key:
                tab_index = i
                break
        if tab_index is None:
            return
        tab = self.folder_tabs[tab_index]
        tab["items"] = items
        tab["status"] = "ready"

        if tab_index == self.active_folder_index:
            self.audio_items = items
            self.audio_root = folder
            self.current_song_index = None
            self.viewed_song_index = None
            self._refresh_song_list()
            self._update_controls_state()
            self._start_bg_cache()
            self._restore_reload_highlight()   # 重载后恢复播放曲目高亮（V1.12.15）
        self._refresh_folder_list()

    def _restore_reload_highlight(self) -> None:
        """「重载」后把正在播放的曲目重新高亮（V1.12.15）。

        文件仍存在 → 选中并滚动到该行；已被删除 → 清除待恢复标记，
        播放继续但列表无高亮。
        """
        path = getattr(self, "_reload_restore_path", None)
        if not path:
            return
        self._reload_restore_path = None
        key = os.path.normcase(path)
        for i, item in enumerate(self.audio_items):
            if os.path.normcase(str(item.get("path") or "")) == key:
                self.current_song_index = i
                self.viewed_song_index = i
                try:
                    self.song_list.selection_clear(0, "end")
                    self.song_list.selection_set(i)
                    self.song_list.see(i)
                except tk.TclError:
                    pass
                self._update_controls_state()
                self._refresh_il_buttons()
                return

    def _start_bg_cache(self) -> None:
        """启动后台时长缓存（针对当前 audio_items，静默后台，不占用主状态条）。

        每次调用 _bg_cache_gen 自增，切换文件夹后旧缓存线程自动退出。
        """
        self._scan_total = len(self.audio_items)
        self._scan_done = 0
        self._bg_cache_gen += 1
        gen = self._bg_cache_gen
        threading.Thread(
            target=self._bg_cache_thread, args=(gen,), daemon=True
        ).start()

    def _bg_cache_thread(self, generation: int) -> None:
        """后台子线程：用 mutagen 获取时长（不触碰音频线程，避免撕裂）。"""
        items_snapshot = self.audio_items
        total = len(items_snapshot)
        for i, item in enumerate(items_snapshot):
            if generation != self._bg_cache_gen:
                return
            if item.get("missing"):       # 不可用文件不读元数据（V1.15.2）
                continue
            path = item.get("path")
            if path:
                dur = get_duration_mutagen(path)
                item["duration"] = dur
            self.root.after(0, lambda idx=i, d=item.get("duration"):
                           self._on_duration_cached(idx, d))
        # 时长缓存静默后台执行：不再占用主状态条（状态“就绪”由扫描完成统一置位）

    def _on_duration_cached(self, index: int, duration: float | None) -> None:
        """主线程回调：更新信息面板中的时长（若仍在查看该歌曲）。"""
        if self.viewed_song_index != index:
            return
        if "时长" in self.song_info_labels:
            self.song_info_labels["时长"].set(
                format_time(duration) if duration else "未知")

    @staticmethod
    def _song_sort_key(item: dict) -> tuple:
        """排序：目录层级 → 专辑名称 → 音轨号 → 文件名。"""
        display = item.get("display") or ""
        # 提取目录层级（根目录文件优先，子目录按名称排序）
        dir_path = os.path.dirname(display).replace("\\", "/")
        if dir_path in ("", "."):
            dir_parts = ()
        else:
            dir_parts = tuple(dir_path.split("/"))
        album = (item.get("album") or "").lower()
        track = item.get("track")
        track_key = track if isinstance(track, int) and track > 0 else 999999
        filename = os.path.basename(display).lower()
        return (dir_parts, album, track_key, filename)

    @staticmethod
    def _get_metadata(path: str) -> tuple[int | None, str, str]:
        """从音频元数据中读取音轨号（整数）、专辑名和歌手名。

        Returns:
            (track_number, album_name, artist_name) —— track_number 为 None 表示读取失败。
        """
        try:
            from mutagen import File as MutagenFile
        except Exception:
            return None, "", ""
        try:
            audio = MutagenFile(path, easy=True)
        except Exception:
            return None, "", ""
        if not audio or not audio.tags:
            return None, "", ""
        import re
        tags = {k.lower(): v for k, v in audio.tags.items()}
        # 读取专辑
        album = ""
        album_values = tags.get("album")
        if album_values:
            album = str(album_values[0]) if isinstance(album_values, (list, tuple)) else str(album_values)
        # 读取歌手
        artist = ""
        artist_values = tags.get("artist")
        if artist_values:
            artist = str(artist_values[0]) if isinstance(artist_values, (list, tuple)) else str(artist_values)
        # 读取音轨号
        for key in ("tracknumber", "track", "trck"):
            if key not in tags:
                continue
            values = tags.get(key)
            if not values:
                continue
            raw = str(values[0]) if isinstance(values, (list, tuple)) else str(values)
            match = re.search(r"\d+", raw)
            if match:
                try:
                    return int(match.group(0)), album, artist
                except ValueError:
                    return None, album, artist
        return None, album, artist

    def _refresh_song_list(self) -> None:
        """刷新 Listbox 中的歌曲显示（空态文案按当前选中项区分；不可用项置灰）。"""
        self.song_list.delete(0, "end")
        self._hide_song_del()
        if not self.audio_items:
            if self.active_is_default:
                self.song_list.insert("end", "默认播放列表为空")
            elif (self.active_folder_index is not None
                    and 0 <= self.active_folder_index < len(self.folder_tabs)
                    and self.folder_tabs[self.active_folder_index].get("status")
                    == "loading"):
                self.song_list.insert("end", "正在扫描文件夹...")
            elif self.folder_tabs:
                self.song_list.insert("end", "文件夹内暂无歌曲")
            else:
                self.song_list.insert("end", "尚未加载文件夹")
            self._refresh_status_bar()
            return
        for i, item in enumerate(self.audio_items):
            self.song_list.insert("end", item.get("display") or "")
            if item.get("missing"):
                # 文件已被移动/删除：置灰（点击时弹窗询问，V1.15.2）
                self.song_list.itemconfig(i, foreground=MISSING_FG)
        self._refresh_status_bar()

    # ==================================================================
    # 歌曲列表交互
    # ==================================================================

    def _on_song_select(self, _event: tk.Event) -> None:
        """单击歌曲列表项 → 仅更新右侧歌曲信息面板，不切歌。"""
        if not self.audio_items:
            return
        selection = self.song_list.curselection()
        if not selection:
            return
        index = selection[0]
        if index >= len(self.audio_items):
            return
        if self.audio_items[index].get("missing"):
            # 不可用文件：不当成普通选中，改弹窗询问（V1.15.2）
            self.root.after(0, lambda i=index: self._on_missing_song_clicked(i))
            return
        self.viewed_song_index = index
        self._show_song_info_for_index(index)
        self._refresh_il_buttons()

    # ==================================================================
    # 歌曲信息面板
    # ==================================================================

    def _show_song_info_for_index(self, index: int) -> None:
        """点击歌曲 → 立即显示"正在加载…"，子线程加载信息，支持取消。"""
        if index < 0 or index >= len(self.audio_items):
            self._clear_song_info()
            return

        # 立即标记"正在加载"
        for var in self.song_info_labels.values():
            var.set("正在加载...")

        # 取消上一个未完成的加载请求
        self._info_req_id += 1
        req_id = self._info_req_id

        # 捕获当前快照传给子线程
        item = self.audio_items[index]
        threading.Thread(
            target=self._load_info_thread,
            args=(index, req_id, item),
            daemon=True,
        ).start()

    def _load_info_thread(self, index: int, request_id: int,
                          item: dict) -> None:
        """子线程：收集歌曲信息，完成后投递到主线程。"""
        path = item.get("path") or ""

        info: dict[str, str] = {}

        # 时长（已缓存直接用，否则显示"计算中"）
        dur = item.get("duration")
        info["时长"] = format_time(dur) if dur is not None else "计算中..."

        # 格式
        _, ext = os.path.splitext(path)
        info["格式"] = ext.upper() if ext else "未知"

        # 文件大小
        try:
            size = os.path.getsize(path)
            if size < 1024:
                info["文件大小"] = f"{size} B"
            elif size < 1048576:
                info["文件大小"] = f"{size / 1024:.1f} KB"
            else:
                info["文件大小"] = f"{size / 1048576:.1f} MB"
        except OSError:
            info["文件大小"] = "未知"

        # 专辑
        album = item.get("album")
        info["专辑"] = album if album else "无"

        # 音轨号
        track = item.get("track")
        info["音轨号"] = str(track) if track is not None else "无"

        # 歌词
        lrc = item.get("lrc")
        if lrc and os.path.exists(lrc):
            info["歌词"] = f"已匹配"
        else:
            info["歌词"] = "未匹配"

        # 回到主线程应用结果
        self.root.after(0, lambda: self._apply_info(index, info, request_id))

    def _apply_info(self, index: int, info: dict[str, str],
                    request_id: int) -> None:
        """主线程：若请求未过期且用户仍在查看该歌曲，应用信息。"""
        if request_id != self._info_req_id:
            return  # 已被更新的请求取消
        if self.viewed_song_index != index:
            return  # 用户已切换到其他歌曲
        for field, var in self.song_info_labels.items():
            var.set(info.get(field, "-"))

    def _clear_song_info(self) -> None:
        """清空歌曲信息面板。"""
        self.viewed_song_index = None
        for var in self.song_info_labels.values():
            var.set("-")
        self._refresh_il_buttons()

    def _play_viewed_song(self) -> None:
        """播放当前在信息面板中查看的歌曲。"""
        if self._track_switch_guard():
            return
        if self.viewed_song_index is None:
            return
        if self.viewed_song_index < 0 or self.viewed_song_index >= len(self.audio_items):
            return
        if self.audio_items[self.viewed_song_index].get("missing"):
            self._on_missing_song_clicked(self.viewed_song_index)
            return
        self._load_track_by_index(self.viewed_song_index, autoplay=True)

    # ==================================================================
    # 打开文件 / 加载
    # ==================================================================

    def _open_any(self) -> None:
        """「打开…」：统一入口（V1.15.1 起不再区分文件 / 文件夹）。

        具体选择与结果落地全部在 `select_file.FileSelector`：
        窗口内全屏 Frame（可混选文件夹 + 音频，支持 Ctrl / Shift），
        选中的文件夹走 `_add_folder`，音频走直接加载或插播队列。
        """
        FileSelector(self).open()

    def _make_external_item(self, path: str) -> dict:
        """为「打开文件」构造插播项（字段与文件夹扫描项一致，V1.15.0）。"""
        try:
            lrc = self._find_lrc_for_audio(path)
        except Exception:
            lrc = None
        return {
            "path": path,
            "lrc": lrc,
            "display": os.path.basename(path),
            "track": None,
            "album": None,
            "artist": None,
            "duration": get_duration_mutagen(path),
        }

    def _load_audio_file(self, path: str) -> bool:
        """加载音频文件到引擎。成功返回 True。

        不预检 `engine.ready`（V1.9.2 修复）：引擎 pending（重量级模块尚未
        导入完成）时 `engine.load()` 会先同步探测一次；原预检使该兜底不可达，
        导致双击文件打开时无法播放。
        """
        success = self.engine.load(path)
        if not success:
            return False
        self.audio_path = path
        self._sync_song_list_selection(path)
        self.duration = self.engine.get_duration(path)
        self._configure_seek_range()
        self._reset_playback_state()
        self._update_info()
        self._update_cover(path)
        self._update_controls_state()
        return True

    def _sync_song_list_selection(self, path: str) -> None:
        """若打开的文件在歌曲列表中，同步选中状态。"""
        self.current_song_index = None
        self.song_list.selection_clear(0, "end")
        for index, item in enumerate(self.audio_items):
            if item.get("path") == path:
                self.current_song_index = index
                self.song_list.selection_set(index)
                self.song_list.see(index)
                break

    def _load_track_by_index(self, index: int, autoplay: bool = True) -> None:
        """按索引加载并播放歌曲列表中的曲目。"""
        if self._track_switch_guard():
            return
        if index < 0 or index >= len(self.audio_items):
            return
        if self.audio_items[index].get("missing"):
            item = self.audio_items[index]
            self._hint_status(
                f"歌曲文件不可用：{item.get('display') or ''}", kind="warning")
            return
        path = self.audio_items[index].get("path")
        if not path:
            return
        self.current_song_index = index
        self.viewed_song_index = index
        self.song_list.selection_clear(0, "end")
        self.song_list.selection_set(index)
        self.song_list.see(index)
        self._load_audio_file(path)
        lrc_path = self.audio_items[index].get("lrc")
        if lrc_path and os.path.exists(lrc_path):
            self._load_lrc_file(lrc_path)
        else:
            self._apply_placeholder_lrc(path)
        self._refresh_status_bar()
        if autoplay:
            self._play()

    # ==================================================================
    # LRC 歌词
    # ==================================================================

    def _auto_load_lrc(self, audio_path: str) -> None:
        """自动查找并加载与音频同目录同名的 .lrc 文件；缺失时用占位歌词。

        V1.14.3：无歌词文件且启用了自动字幕时，后台转写生成歌词时间轴
        （触发点在 `_apply_placeholder_lrc()`，覆盖所有无歌词路径，V1.14.5）。
        """
        candidate = self._find_lrc_for_audio(audio_path)
        if candidate:
            self._load_lrc_file(candidate)
        else:
            self._apply_placeholder_lrc(audio_path)

    def _apply_placeholder_lrc(self, audio_path: str) -> None:
        """无歌词文件时的内存占位歌词（[00:00.00]歌曲名），不写盘。"""
        name = os.path.splitext(os.path.basename(audio_path))[0] or "未命名"
        self.lrc_lines = [(0.0, name)]
        self.lrc_times = [0.0]
        # 占位歌词无翻译（V1.12.0：独立翻译时间轴一并清空）
        self.lrc_trans_lines = []
        self.lrc_trans_times = []
        self._cur_trans_text = ""
        self.current_lrc_index = -1
        self.lrc_path = None          # 无真实歌词文件
        self._refresh_lyric_display()
        self._update_info()
        # 换曲（无歌词路径）：翻译轴与去重记录一并重置（V1.14.16）
        self._trans_done_ts.clear()
        self._trans_done_count = 0
        self._trans_total_count = 0
        self._trans_inflight = 0
        # 无歌词文件 → 作废上一首的转写并尝试自动字幕（V1.14.5）
        self._cancel_auto_subtitle()
        self._maybe_auto_subtitle()

    @staticmethod
    def _find_lrc_for_audio(audio_path: str) -> str | None:
        """查找与音频文件同名的 .lrc 文件。"""
        base, _ = os.path.splitext(audio_path)
        candidate = f"{base}.lrc"
        return candidate if os.path.exists(candidate) else None

    def _load_lrc_file(self, path: str) -> None:
        """加载并解析 LRC 歌词文件。"""
        content = read_text_file(path)
        if content is None:
            self.show_dialog("加载歌词", "无法读取 LRC 文件。", kind="error")
            self._clear_lrc()
            return
        self.lrc_lines, self.lrc_trans_lines = LrcParser.parse_full(content)
        self.lrc_times = [ts for ts, _ in self.lrc_lines]
        self.lrc_trans_times = [ts for ts, _ in self.lrc_trans_lines]
        self._cur_trans_text = ""
        self.current_lrc_index = -1
        self.lrc_path = path
        self._refresh_lyric_display()
        self._update_info()
        self._cancel_auto_subtitle()   # 有真实歌词 → 作废进行中的转写（V1.14.5）
        self._trans_done_ts.clear()    # 新歌词 → 翻译去重记录重置（V1.14.16）
        self._trans_done_count = 0
        self._trans_total_count = 0
        self._trans_inflight = 0
        self._maybe_auto_translate()   # 外语歌词自动翻译（V1.14.0）

    def _clear_lrc(self) -> None:
        """清除当前歌词数据（含独立翻译时间轴，V1.12.0）。"""
        self.lrc_lines.clear()
        self.lrc_times.clear()
        self.lrc_trans_lines.clear()
        self.lrc_trans_times.clear()
        self._trans_done_ts.clear()    # V1.14.16
        self._trans_done_count = 0
        self._trans_total_count = 0
        self._trans_inflight = 0
        self._cur_trans_text = ""
        self.current_lrc_index = -1
        self.lrc_path = None
        self._refresh_lyric_display()
        self._update_info()

    def _refresh_lyric_display(self) -> None:
        """刷新歌词显示区（翻译行 + 桌面歌词条；V1.12.0 翻译独立轴）。"""
        if not self.lrc_lines:
            self.now_line_var.set(
                "未加载歌词" if self.lrc_path is None else "未找到时间轴歌词")
            self._cur_trans_text = ""
            self.trans_line_var.set("")
            self._update_lyric_overlay()
            self._update_lyric_bar()
            return
        self.now_line_var.set(self.lrc_lines[0][1])
        self._sync_translation()
        self._update_lyric_overlay()
        self._update_lyric_bar()

    # ==================================================================
    # 信息行
    # ==================================================================

    def _update_info(self) -> None:
        """更新「音频: xxx | 歌词: xxx/xxx」信息行。"""
        audio_name = os.path.basename(self.audio_path) if self.audio_path else "未选择"
        current_lyric_count = (self.current_lrc_index + 1) if self.lrc_lines else "---"
        total_lyric_count = len(self.lrc_lines) if self.lrc_lines else "---"
        self.info_var.set(f"音频: {audio_name} | 歌词: {current_lyric_count} / {total_lyric_count}")
        self._refresh_window_title()

    def _refresh_window_title(self) -> None:
        """刷新窗口标题（V1.11.1）。

        已加载曲目：「歌曲名 - Player PRO Vx.y.z」；未加载：「Player PRO Vx.y.z」
        （不再附加「缩小兼容模式」，小屏提示仅保留在状态栏）。
        """
        path = getattr(self, "audio_path", None)
        try:
            if path:
                name = os.path.splitext(os.path.basename(path))[0]
                self.root.title(f"{name} - {APP_NAME} V{APP_VERSION}")
            else:
                self.root.title(f"{APP_NAME} V{APP_VERSION}")
        except tk.TclError:
            pass

    @staticmethod
    def _is_windows_11() -> bool:
        """是否 Windows 11（build ≥ 22000；V1.13.8）。"""
        if os.name != "nt":
            return False
        try:
            return sys.getwindowsversion().build >= 22000
        except Exception:
            return False

    def _apply_title_bar_style(self) -> None:
        """设置窗口标题栏配色（V1.12.13，Windows DWM；V1.12.14 可重复调用）。

        不再使用 pywinstyles：其 `detect()` 用 `GetParent(winfo_id())`，对 Tk
        根窗口常返回 0（应走 `GetAncestor(..., GA_ROOT)`），且把 `#RRGGBB`
        直接当 COLORREF 传入（DWM 需要 `0x00BBGGRR`）。这里直接调 DWM 属性：
        20=深色模式（Win10 1809+）、35=标题栏背景、36=标题文字（Win11）。
        非 Windows 或调用失败时静默退化为系统默认外观。
        **V1.13.8：非 Win11 完全不调 DWM**，标题栏保持系统默认外观。
        """
        if os.name != "nt":
            return
        if not self._is_windows_11():
            return
        try:
            import ctypes
            import ctypes.wintypes as wintypes
            user32 = ctypes.windll.user32
            dwm = ctypes.windll.dwmapi
            user32.GetAncestor.restype = wintypes.HWND
            user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            self.root.update_idletasks()   # 确保顶层 wrapper HWND 已建立
            hwnd = (user32.GetAncestor(self.root.winfo_id(), 2)   # GA_ROOT
                    or self.root.winfo_id())

            def _colorref(hex_color: str) -> int:
                r = int(hex_color[1:3], 16)
                g = int(hex_color[3:5], 16)
                b = int(hex_color[5:7], 16)
                return r | (g << 8) | (b << 16)

            def _set(attr: int, value: int) -> None:
                val = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), ctypes.c_uint(attr),
                    ctypes.byref(val), ctypes.sizeof(val))

            _set(20, 1)                     # DWMWA_USE_IMMERSIVE_DARK_MODE
            _set(35, _colorref(BG_COLOR))   # DWMWA_CAPTION_COLOR（Win11+）
            _set(36, _colorref(FG_COLOR))   # DWMWA_TEXT_COLOR（Win11+）
        except Exception:
            pass

    # ==================================================================
    # 歌词偏移写入文件（V1.12.15）
    # ==================================================================

    def _confirm_apply_lrc_offset(self, offset_units: float) -> None:
        """「应用」歌词偏移前的全窗口二次确认（V1.12.15；V1.12.16 改用 show_dialog）。

        offset_units 与滑块单位一致（10ms/格，正值=歌词延后）。确认后把该
        偏移永久写入当前 `.lrc` 的所有带时间戳的行（含 `[tr]` 翻译行；文件
        第一行标题不处理），再把偏移重置为 0（歌词显示时机不变）。
        """
        if not self.lrc_path or not os.path.isfile(self.lrc_path):
            self._hint_status("当前没有歌词文件，无法应用偏移", kind="warning")
            return
        if self._dialog_open:
            return
        ms = int(round(offset_units * 10))
        name = os.path.basename(self.lrc_path)
        if ms == 0:
            body = f"{name}\n\n当前偏移为 0ms，歌词时间戳不会改变。\n\n是否继续？"
        else:
            body = (f"{name}\n\n"
                    f"将把 {ms:+d}ms 写入歌词文件：除第一行标题外，所有带时间戳\n"
                    "的行（含翻译行）都按此值调整，然后把偏移重置为 0\n"
                    "（歌词显示时机保持不变）。\n\n是否继续？")
        ans = self.show_dialog(
            "应用歌词偏移", body, kind="success",
            buttons=(("应用", "apply"), ("取消", "cancel")))
        if ans == "apply":
            self._do_apply_lrc_offset(offset_units)

    def _do_apply_lrc_offset(self, offset_units: float) -> None:
        """确认后执行：写回歌词时间戳并把偏移归 0（V1.12.15）。"""
        ok, msg = self._apply_lrc_offset_to_file(offset_units)
        self._hint_status(msg, kind="success" if ok else "error")
        if not ok:
            return
        self.lrc_offset = 0
        try:
            self.op.lrc_offset_var.set(0)
            self.op.lrc_offset_val.config(
                text="0ms", fg=self.op.lrc_offset_color(0))
        except Exception:
            pass
        self._schedule_config_save()
        self._sync_lyrics(self._current_time())

    def _apply_lrc_offset_to_file(self,
                                  offset_units: float) -> tuple[bool, str]:
        """把偏移量（单位 10ms）写入歌词文件时间戳（V1.12.15）。

        规则：跳过第 1 行（标题）；其余行里所有 `[mm:ss(.xx)]` 与
        `[tr mm:ss(.xx)]` 时间标签统一 +offset；无时间戳的行保持原样。
        """
        path = self.lrc_path
        if not path or not os.path.isfile(path):
            return False, "当前没有歌词文件，无法应用偏移"
        import re
        delta = offset_units * 10 / 1000.0          # 秒
        try:
            text = read_text_file(path)
        except Exception:
            return False, "读取歌词文件失败"
        time_tag = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
        tr_tag = re.compile(r"\[\s*tr\s+(\d+):(\d+(?:\.\d+)?)\s*\]",
                            re.IGNORECASE)
        changed = 0

        def _fmt(seconds: float) -> str:
            total = int(round(max(0.0, seconds) * 1000))
            minutes, rem = divmod(total, 60000)
            secs, millis = divmod(rem, 1000)
            return f"{minutes:02d}:{secs:02d}.{millis:03d}"

        def _shift_tr(match) -> str:
            nonlocal changed
            changed += 1
            t = int(match.group(1)) * 60 + float(match.group(2)) + delta
            return f"[tr {_fmt(t)}]"

        def _shift_time(match) -> str:
            nonlocal changed
            changed += 1
            t = int(match.group(1)) * 60 + float(match.group(2)) + delta
            return f"[{_fmt(t)}]"

        out: list[str] = []
        for idx, line in enumerate(text.splitlines()):
            if idx == 0 or not line.strip():
                out.append(line)      # 第一行标题 / 空行不处理
                continue
            new_line = tr_tag.sub(_shift_tr, line)
            new_line = time_tag.sub(_shift_time, new_line)
            out.append(new_line)
        if changed == 0:
            return False, "歌词文件里没有可调整的时间戳"
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fp:
                fp.write("\n".join(out) + "\n")
        except Exception:
            return False, "写入歌词文件失败"
        # 重新加载（时间轴已改，稍后偏移归 0 → 显示时机不变）
        try:
            self._load_lrc_file(path)
        except Exception:
            pass
        ms = int(round(offset_units * 10))
        return True, f"已应用 {ms:+d}ms 到歌词文件（{changed} 处时间戳）"

    def _refresh_footer_info(self) -> None:
        """刷新操作栏底部「已陪伴你 X 小时时光」（V1.12.0，圆整小时）。"""
        hours = int(max(0.0, self._played_seconds) // 3600)
        try:
            self.op.set_footer_hours(hours)
        except Exception:
            pass

    # ==================================================================
    # 进度条
    # ==================================================================

    def _configure_seek_range(self) -> None:
        """根据时长设置进度条的取值范围。"""
        if self.duration and self.duration > 0:
            self.seek_scale.config(from_=0.0, to=self.duration, state="normal")
        else:
            self.seek_scale.config(from_=0.0, to=100.0, state="disabled")
        self.seek_var.set(0.0)

    def _on_seek_press(self, _event: tk.Event) -> None:
        """进度条拖动开始：覆盖取消条到按钮区上方。"""
        if not self.engine.ready or not self.audio_path or self.duration is None:
            return
        self.user_seeking = True
        self._cancel_frame.place(in_=self._btn_container,
                                 relx=0, rely=0, relwidth=1, relheight=1)

    def _on_seek_release(self, _event: tk.Event) -> None:
        """进度条拖动结束：在取消条上则不跳转（继续当前播放），否则跳转。"""
        if not self.engine.ready or not self.audio_path or self.duration is None:
            return
        target = float(self.seek_var.get())
        self.user_seeking = False
        self._cancel_frame.place_forget()
        if not self._is_pointer_in_cancel():
            self._seek_to(target)

    def show_dialog(self, title: str, message: str, kind: str = "info",
                buttons: tuple[tuple[str, str], ...] | None = None,
                confirm_twice: bool = False,
                checkbox: str | None = None,
                checkbox_state: dict | None = None) -> str:
        """全窗口模态弹窗（窗口内 Frame 遮罩 + 入场动画）。

        实现：在主窗口内 `place` 一个铺满的遮罩 Frame + 居中对话框，**不新建窗口**
        （不产生额外任务栏项/焦点抢占/置顶问题）；模态用 `wait_variable` 同步等待。
        - `kind` 决定配色（info/question 蓝、success 绿、warning 黄、
          error/danger 红，见 `DIALOG_KINDS`）；
        - `buttons` 为 `(文字, 返回值)` 序列，返回被点击项的返回值；
          Esc 等同点最后一项（通常是「取消」）；
        - `confirm_twice=True`：第一个按钮需点两次（第二次变红），
          3 秒未再点自动复原；
        - `checkbox`（V1.15.6）：在消息下方显示一个复选框（文字即该参数）；
          传入 `checkbox_state` dict 时，关闭前把 `{"checked": bool}` 写入其中。
        动画：① 中心一点横向拉成线 → ② 线纵向展开成面，
        展开过程中文本与按钮自上而下依次露出。
        """
        if buttons is None:
            buttons = (("确定", "ok"),)
        if getattr(self, "_closing", False):
            return buttons[-1][1]        # 正在关窗：不再开新模态（V1.15.12）
        bg, accent = DIALOG_KINDS.get(kind, DIALOG_KINDS["info"])
        panel_bg = SUBTLE_COLOR
        result: dict[str, str | None] = {"value": None}
        self._dialog_open = True

        try:
            self.root.update_idletasks()
            w = self.root.winfo_width()
        except tk.TclError:
            w = 0
        if w <= 1:
            w = self.screen_w

        # ---------- ① 背景：直接铺满，无渐变 ----------
        overlay = tk.Frame(self.root, bg=bg)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.lift()
        # 整窗背景皮肤（V1.15.14：整个窗口四周一圈完整边框，含 shortside_mid；
        # 放在最底层，透明中部露出 kind 底色，居中弹窗面板盖在上面）
        bg_skin = tk.Label(overlay, bd=0, highlightthickness=0, bg=bg)
        bg_skin.place(x=0, y=0, relwidth=1, relheight=1)
        btn_skin.attach(bg_skin, short_mid=True)

        wrap = max(260, min(int(w * 0.6), self._px(560)))
        line_h = self._px(6)          # 中心点/线高度（V1.13.0：更明显）
        # ---------- ② 起点：line_h×line_h 的**纯强调色**方块 ----------
        # 注意：线阶段不带边框、子控件全部隐藏，否则内部 panel_bg 会盖住强调色
        dlg = tk.Frame(overlay, bg=accent, padx=24, pady=20)
        dlg.place(relx=0.5, rely=0.5, anchor="center",
                  width=line_h, height=line_h)

        title_lbl = tk.Label(dlg, text=title, bg=panel_bg, fg=accent,
                             font=self.title_font)
        msg_lbl = tk.Label(dlg, text=message, bg=panel_bg, fg=FG_COLOR,
                           font=self.info_font, justify="center",
                           wraplength=wrap)
        # 可选复选框（V1.15.6：如导入主题冲突时「为之后所有冲突应用」）
        chk_var: tk.BooleanVar | None = None
        chk_frame: tk.Frame | None = None
        if checkbox:
            chk_var = tk.BooleanVar(master=self.root, value=False)
            chk_frame = tk.Frame(dlg, bg=panel_bg)
            tk.Checkbutton(
                chk_frame, text=checkbox, variable=chk_var,
                bg=panel_bg, fg=FG_COLOR, selectcolor=ENTRY_BG,
                activebackground=panel_bg, activeforeground=FG_COLOR,
                font=self.button_font_sm, highlightthickness=0, bd=0,
                anchor="w", justify="left", wraplength=wrap,
            ).pack(anchor="w")
        row = tk.Frame(dlg, bg=panel_bg)
        title_lbl.pack(pady=(0, 12))
        msg_lbl.pack(pady=(0, 16))
        if chk_frame is not None:
            chk_frame.pack(pady=(0, 12))
        row.pack()
        state = {"armed": not confirm_twice}
        done = tk.BooleanVar(master=self.root, value=False)
        esc_bind = ""
        shell: dict[str, tk.Button] = {}
        anim = {"id": None}
        closing = {"on": False}

        def _close(value: str) -> None:
            if closing["on"]:
                return
            closing["on"] = True
            result["value"] = value
            if checkbox_state is not None and chk_var is not None:
                try:
                    checkbox_state["checked"] = bool(chk_var.get())
                except tk.TclError:
                    pass
            if anim["id"] is not None:
                try:
                    self.root.after_cancel(anim["id"])
                except Exception:
                    pass
                anim["id"] = None
            try:
                self.root.unbind("<Escape>", esc_bind)
            except Exception:
                pass
            # 收回动画（V1.13.0）：面板 → 线 → 点，总计约 230ms
            cur_w = max(line_h, dlg.winfo_width())
            cur_h = max(line_h, dlg.winfo_height())

            def _shrink_y(e):
                dlg.place_configure(
                    width=cur_w,
                    height=max(line_h, round(cur_h - (cur_h - line_h) * e)))

            def _shrink_x(e):
                dlg.place_configure(
                    width=max(line_h, round(cur_w - (cur_w - line_h) * e)),
                    height=line_h)

            def _finish_close() -> None:
                try:
                    overlay.destroy()
                except tk.TclError:
                    pass
                try:
                    done.set(True)
                except tk.TclError:
                    pass

            _tween(130, _shrink_y,
                   lambda: (_to_line(), _tween(100, _shrink_x, _finish_close)))

        def _rearm() -> None:
            state["armed"] = False
            btn = shell.get("primary")
            if btn is not None:
                try:
                    btn.config(text=buttons[0][0], fg=BG_COLOR)
                except tk.TclError:
                    pass

        def _on_primary(value: str) -> None:
            if closing["on"]:
                return
            if not state["armed"]:
                state["armed"] = True
                btn = shell.get("primary")
                if btn is not None:
                    try:
                        btn.config(text="确定？再点一次", fg=DANGER_FG)
                    except tk.TclError:
                        pass
                self.root.after(3000, _rearm)
                return
            _close(value)

        primary_item = buttons[0]
        others = list(buttons[1:])
        cancel_items = [b for b in others if b[1] == "cancel" or b[0] == "取消"]
        middle_items = [b for b in others if b not in cancel_items]
        ordered = (cancel_items + middle_items + [primary_item]
                if len(buttons) > 1 else [primary_item])
        for text, value in ordered:
            is_primary = (text, value) == primary_item
            cmd = (lambda v=value: _on_primary(v)) if (is_primary and confirm_twice) \
                else (lambda v=value: _close(v))
            if is_primary:
                # 弹窗按钮不用皮肤（V1.15.14）
                btn = SkinButton(row, text=text, command=cmd,
                                 no_skin=True,
                                 bg=accent, fg=BG_COLOR, font=self.button_font,
                                activebackground=BG_COLOR, activeforeground=accent,
                                relief="flat", padx=18, pady=5)
                shell["primary"] = btn
            else:
                btn = SkinButton(row, text=text, command=cmd,
                                 no_skin=True,
                                 bg=BG_COLOR, fg=FG_COLOR, font=self.button_font,
                                 activebackground=accent, activeforeground=BG_COLOR,
                                relief="flat", padx=18, pady=5)
            btn.pack(side="left", padx=8)

        # ---------- 量出终点尺寸（先切回面板样式量，再切回线条样式） ----------
        dlg.configure(bg=panel_bg, highlightthickness=2,
                      highlightbackground=accent)
        dlg.update_idletasks()
        target_w = min(dlg.winfo_reqwidth(), max(120, w - 40))
        target_h = dlg.winfo_reqheight()
        # 回到「纯强调色线条」阶段：无边框、内容隐藏
        title_lbl.pack_forget()
        msg_lbl.pack_forget()
        if chk_frame is not None:
            chk_frame.pack_forget()
        row.pack_forget()
        dlg.configure(bg=accent, highlightthickness=0)

        def _tween(ms, on_frame, on_done=None):
            # 「动画」档位为「关闭」时不做补间：直接到终态（V1.15.8）
            if not utils.anim_dialog_enabled():
                try:
                    on_frame(1.0)
                    if on_done is not None:
                        on_done()
                except tk.TclError:
                    pass
                return
            t0 = time.monotonic()
            def step():
                anim["id"] = None
                try:
                    t = min(1.0, (time.monotonic() - t0) * 1000.0 / max(1, ms))
                    on_frame(1 - (1 - t) ** 3)      # ease-out cubic
                    if t < 1.0:
                        anim["id"] = self.root.after(12, step)
                    elif on_done is not None:
                        on_done()
                except tk.TclError:
                    pass
            step()

        def _grow_x(e):                              # 点 → line_h 高强调色横线
            dlg.place_configure(
                width=max(line_h, round(line_h + (target_w - line_h) * e)),
                height=line_h)

        def _to_panel():                             # 线 → 面板：换回面板样式并放出内容
            title_lbl.pack(pady=(0, 12))
            msg_lbl.pack(pady=(0, 16))
            if chk_frame is not None:
                chk_frame.pack(pady=(0, 12))
            row.pack()
            dlg.configure(bg=panel_bg, highlightthickness=2,
                          highlightbackground=accent,
                          highlightcolor=accent)

        def _to_line():                              # 面板 → 线：隐藏内容并变回纯强调色
            title_lbl.pack_forget()
            msg_lbl.pack_forget()
            if chk_frame is not None:
                chk_frame.pack_forget()
            row.pack_forget()
            dlg.configure(bg=accent, highlightthickness=0)
            dlg.place_configure(height=line_h)

        def _grow_y(e):                              # line_h 线 → 面板高度
            dlg.place_configure(width=target_w,
                        height=max(line_h,
                                   round(line_h + (target_h - line_h) * e)))

        def _anim_done():
            nonlocal esc_bind
            if closing["on"]:
                return
            esc_bind = self.root.bind("<Escape>",
                                    lambda e: _close(buttons[-1][1]), add="+")

        # ---------- 入场：点→线、线→面 ----------
        _tween(200, _grow_x,
               lambda: (_to_panel(), _tween(180, _grow_y, _anim_done)))

        utils.modal_wait_begin(done)
        try:
            self.root.wait_variable(done)
        except tk.TclError:
            pass
        finally:
            utils.modal_wait_end(done)
        self._dialog_open = False
        return result["value"] or buttons[-1][1]

    def show_dialog_checked(self, title: str, message: str,
                            kind: str = "info",
                            buttons: tuple[tuple[str, str], ...] | None = None,
                            checkbox: str = "") -> tuple[str, bool]:
        """同 `show_dialog`，但带一个复选框；返回 `(按钮值, 是否勾选)`（V1.15.6）。"""
        state = {"checked": False}
        value = self.show_dialog(
            title, message, kind=kind, buttons=buttons,
            checkbox=checkbox or None, checkbox_state=state)
        return value, bool(state.get("checked"))

    def _is_pointer_in_cancel(self,
                              cancel_widget: tk.Widget | None = None) -> bool:
        """判断当前鼠标指针是否在取消条范围内。"""
        widget = cancel_widget or self._cancel_frame
        try:
            x = self.root.winfo_pointerx() - widget.winfo_rootx()
            y = self.root.winfo_pointery() - widget.winfo_rooty()
            return (0 <= x <= widget.winfo_width()
                    and 0 <= y <= widget.winfo_height())
        except Exception:
            return False

    def _on_seek_changed(self, value: str) -> None:
        """进度条拖动中，实时更新时间与歌词预览。"""
        if not self.user_seeking:
            return
        try:
            target = float(value)
        except ValueError:
            return
        self._set_time_display(target)
        self._sync_lyrics(target)

    # ==================================================================
    # 播放控制
    # ==================================================================

    def _play(self) -> None:
        """开始播放（内部方法）。"""
        if not self.engine.ready or not self.audio_path:
            return
        start_at = self.base_time if self.base_time > 0 else 0.0
        self.engine.play(start=start_at)
        self.is_playing = True
        self.is_paused = False
        self.play_started_at = time.monotonic() - start_at
        self.play_pause_btn.config(text="暂停")

    def _toggle_play_pause(self) -> None:
        """播放/暂停切换按钮回调。"""
        if self._dialog_open:      # 全窗口弹窗打开时不响应空格（V1.12.20）
            return
        if not self.engine.ready or not self.audio_path:
            return
        if not self.is_playing:
            # 停止 → 播放
            self._play()
            self.play_pause_btn.config(text="暂停")
        elif self.is_paused:
            # 暂停 → 恢复
            self.engine.unpause()
            self.is_paused = False
            self.play_started_at = time.monotonic() - self.base_time
            self.play_pause_btn.config(text="暂停")
        else:
            # 播放中 → 暂停
            self.engine.pause()
            self.base_time = self._current_time()
            self.is_paused = True
            self.play_pause_btn.config(text="播放")

    def _stop(self) -> None:
        """停止播放。"""
        if not self.engine.ready:
            return
        self.engine.stop()
        self._reset_playback_state()

    def _seek_to(self, seconds: float) -> None:
        """跳转到指定秒数。"""
        if self.duration is None:
            return
        seconds = max(0.0, min(seconds, self.duration))
        self.base_time = seconds
        if self.is_playing or self.is_paused:
            self.engine.seek(seconds)
            if self.is_paused:
                self.engine.pause()
            self.play_started_at = time.monotonic() - seconds
            self.is_playing = True
        self.seek_var.set(seconds)
        self._set_time_display(seconds)
        self._sync_lyrics(seconds)

    def _seek_back_10s(self) -> None:
        """后退 10 秒。"""
        if not self.audio_path or self.duration is None:
            return
        current = self._current_time()
        self._seek_to(max(0.0, current - 10.0))

    def _seek_forward_10s(self) -> None:
        """前进 10 秒。"""
        if not self.audio_path or self.duration is None:
            return
        current = self._current_time()
        self._seek_to(min(self.duration, current + 10.0))

    # ==================================================================
    # 歌词编辑期间的操作锁定（V1.8.5）
    # ==================================================================

    def _track_switch_guard(self, what: str = "切换歌曲") -> bool:
        """歌词编辑期间阻止切歌/打开文件：状态栏提示并返回 True（已阻止）。"""
        if not self._play_mode_locked:
            return False
        self._hint_status(f"歌词编辑中，已阻止{what}", kind="warning")
        return True

    def _hint_status(self, text: str, kind: str = "info") -> None:
        """状态栏临时提示（约 2.5 秒后自动恢复「就绪」）。

        kind（V1.13.6）：info / success / warning / error，决定背景闪动的
        强调色（与 `DIALOG_KINDS` 同色）。
        """
        try:
            self._prog_var.set(text)
        except Exception:
            return
        self._flash_status_bar(kind)
        if self._status_hint_timer is not None:
            try:
                self.root.after_cancel(self._status_hint_timer)
            except Exception:
                pass
        self._status_hint_timer = self.root.after(2500, self._clear_status_hint)
        self._check_hint_repeat(text, kind)

    def _check_hint_repeat(self, text: str, kind: str) -> None:
        """重复提示检测（V1.13.8）：3 秒内同一文本达 5 次 → 弹窗一次。"""
        if not text:
            return
        now = time.monotonic()
        hist = self._hint_history.setdefault(text, [])
        cutoff = now - HINT_REPEAT_WINDOW_MS / 1000.0
        while hist and hist[0] < cutoff:
            hist.pop(0)
        hist.append(now)
        if len(hist) < HINT_REPEAT_COUNT:
            return
        hist.clear()                     # 弹过后重新计数，避免连续弹窗
        # 异步弹（不在提示调用链里同步阻塞），已有弹窗时跳过
        self.root.after(0, lambda: self._prompt_repeat_hint(text, kind))

    def _prompt_repeat_hint(self, text: str, kind: str) -> None:
        """对重复出现的信息弹一次全窗口提示（V1.13.8）。"""
        if self._dialog_open:
            return
        self.show_dialog(
            "重复提示",
            f"{text}\n\n该信息在短时间内重复触发，请留意。",
            kind=kind if kind in DIALOG_KINDS else "info")

    def _set_prog_bg(self, bg: str, fg: str = FG_COLOR) -> None:
        """设置状态栏「就绪」段背景/前景色（V1.13.6，闪动动画用）。

        注意：`tk.Frame` 没有 `fg` 选项，必须与 Label 分开配置，否则
        `config(bg=..., fg=...)` 整体抛 TclError 导致背景不生效。
        """
        frame = getattr(self, "_prog_frame", None)
        lbl = getattr(self, "_prog_lbl", None)
        if frame is not None:
            try:
                frame.config(bg=bg)
            except tk.TclError:
                pass
        if lbl is not None:
            try:
                lbl.config(bg=bg, fg=fg)
            except tk.TclError:
                pass

    @staticmethod
    def _mix_color(c1: str, c2: str, t: float) -> str:
        """在两个 #RRGGBB 颜色之间线性插值（t=0 → c1，t=1 → c2）。"""
        t = max(0.0, min(1.0, t))
        try:
            a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
            b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        except (ValueError, IndexError):
            return c2
        return "#{:02x}{:02x}{:02x}".format(
            *[int(round(x + (y - x) * t)) for x, y in zip(a, b)])

    def _cancel_status_flash(self) -> None:
        """停止状态栏闪动并恢复常态配色（V1.13.6）。"""
        if self._status_flash_id is not None:
            try:
                self.root.after_cancel(self._status_flash_id)
            except Exception:
                pass
            self._status_flash_id = None
        self._set_prog_bg(SUBTLE_COLOR, FG_COLOR)

    def _flash_status_bar(self, kind: str = "info") -> None:
        """状态栏背景闪动（V1.13.6）：先白闪一瞬 → 强调色 → 中速淡出。

        强调色取自 `DIALOG_KINDS`（info 蓝 / success 绿 / warning 黄 /
        error 红），淡出时长 `STATUS_FLASH_FADE_MS`。
        """
        accent = DIALOG_KINDS.get(kind, DIALOG_KINDS["info"])[1]
        if self._status_flash_id is not None:
            try:
                self.root.after_cancel(self._status_flash_id)
            except Exception:
                pass
            self._status_flash_id = None
        # 阶段 1：白闪（极短，文字转深色保证可读）
        self._set_prog_bg(STATUS_FLASH_WHITE_COLOR, BG_COLOR)
        self._status_flash_id = self.root.after(
            STATUS_FLASH_WHITE_MS,
            lambda: self._flash_status_accent(accent))

    def _flash_status_accent(self, accent: str) -> None:
        """闪动阶段 2：切到强调色并立即开始淡出（V1.13.7 删除停留阶段）。"""
        self._status_flash_id = None
        self._set_prog_bg(accent, BG_COLOR)
        self._flash_status_fade(accent)

    def _flash_status_fade(self, accent: str) -> None:
        """闪动阶段 3：强调色 → 常态底色中速淡出（ease-out）。"""
        t0 = time.monotonic()

        def step() -> None:
            self._status_flash_id = None
            t = min(1.0, (time.monotonic() - t0) * 1000.0
                    / max(1, STATUS_FLASH_FADE_MS))
            k = 1 - (1 - t) ** 3
            self._set_prog_bg(
                self._mix_color(accent, SUBTLE_COLOR, k),
                self._mix_color(BG_COLOR, FG_COLOR, k))
            if t < 1.0:
                self._status_flash_id = self.root.after(STATUS_FLASH_STEP_MS, step)
            else:
                self._set_prog_bg(SUBTLE_COLOR, FG_COLOR)

        step()

    def _clear_status_hint(self) -> None:
        """清除状态栏临时提示（若有）并恢复「就绪」（幂等）。"""
        if self._status_hint_timer is None:
            return
        try:
            self.root.after_cancel(self._status_hint_timer)
        except Exception:
            pass
        self._status_hint_timer = None
        self._cancel_status_flash()
        # 提示可临时插入：消失后若有后台任务进度则恢复它（V1.14.6）
        if getattr(self, "_busy_status_text", ""):
            try:
                self._prog_var.set(self._busy_status_text)
            except Exception:
                pass
        else:
            self._set_status_ready()

    def _set_edit_lock_buttons(self, locked: bool) -> None:
        """歌词编辑锁定/解锁：禁用或恢复切歌相关按钮（上下曲/打开…/播放此首）。"""
        if locked:
            for w in (self.prev_btn, self.next_btn, self.open_btn):
                try:
                    w.config(state="disabled")
                except Exception:
                    pass
        else:
            try:
                self.open_btn.config(state="normal")
            except Exception:
                pass
            self._update_controls_state()   # 上下曲按“已加载”逻辑恢复
        self._refresh_il_buttons()          # 「播放此首」按钮同步锁定状态

    # ==================================================================
    # 上一曲 / 下一曲
    # ==================================================================

    def _global_playlist(self) -> list[dict]:
        """全局播放列表：所有已打开文件夹的曲目按标签顺序串联（V1.12.0）。"""
        out: list[dict] = []
        for tab in self.folder_tabs:
            items = tab.get("items") or []
            out.extend(items)
        return out

    def _global_index_of(self, path: str | None,
                         playlist: list[dict] | None = None) -> int | None:
        """当前曲目在全局播放列表中的索引（无则 None；V1.12.0）。"""
        if not path:
            return None
        items = playlist if playlist is not None else self._global_playlist()
        for i, it in enumerate(items):
            if it.get("path") == path:
                return i
        return None

    def _load_global_track(self, global_index: int,
                           autoplay: bool = True) -> bool:
        """加载全局列表中的曲目；跨文件夹时自动切换选中文件夹（V1.12.0）。"""
        playlist = self._global_playlist()
        if not (0 <= global_index < len(playlist)):
            return False
        if not playlist[global_index].get("path"):
            return False
        offset = 0
        for fi, tab in enumerate(self.folder_tabs):
            items = tab.get("items") or []
            if global_index < offset + len(items):
                local = global_index - offset
                if fi != self.active_folder_index:
                    self._select_folder_by_index(fi)
                self._load_track_by_index(local, autoplay=autoplay)
                return True
            offset += len(items)
        return False

    def _prev_track(self) -> None:
        """切换到上一首歌曲（全局模式下跨全部已打开文件夹，V1.12.0）。"""
        if self._track_switch_guard():
            return
        if self.global_mode:
            playlist = self._global_playlist()
            if playlist:
                cur = self._global_index_of(self.audio_path, playlist)
                idx = 0 if cur is None else (cur - 1) % len(playlist)
                self._load_global_track(idx, autoplay=True)
                return
        if not self.audio_items:
            return
        if self.current_song_index is None:
            idx = 0
        elif self.current_song_index > 0:
            idx = self.current_song_index - 1
        else:
            idx = len(self.audio_items) - 1
        self._load_track_by_index(idx, autoplay=True)

    def _next_track(self) -> None:
        """下一曲：插播优先，否则按播放模式切歌（全局模式下跨全部文件夹，V1.12.0）。"""
        if self._track_switch_guard():
            return
        if self.interlude_items:
            self._stop()
            self._play_next_interlude()
            return
        if self.global_mode:
            playlist = self._global_playlist()
            if playlist:
                cur = self._global_index_of(self.audio_path, playlist)
                if self.play_mode == "shuffle":
                    if cur is None:
                        idx = random.randrange(len(playlist))
                    elif len(playlist) == 1:
                        idx = 0
                    else:
                        choices = [i for i in range(len(playlist))
                                   if i != cur]
                        idx = random.choice(choices)
                else:
                    idx = 0 if cur is None else (cur + 1) % len(playlist)
                self._load_global_track(idx, autoplay=True)
                return
        if not self.audio_items:
            return
        if self.play_mode == "shuffle":
            # 随机模式：与曲目自然结束的随机逻辑一致
            if self.current_song_index is None:
                idx = random.randrange(len(self.audio_items))
            elif len(self.audio_items) == 1:
                idx = 0
            else:
                choices = [
                    i for i in range(len(self.audio_items))
                    if i != self.current_song_index
                ]
                idx = random.choice(choices)
        elif self.current_song_index is None:
            idx = 0
        elif self.current_song_index < len(self.audio_items) - 1:
            idx = self.current_song_index + 1
        else:
            idx = 0
        self._load_track_by_index(idx, autoplay=True)

    # ==================================================================
    # 播放模式
    # ==================================================================

    def _set_play_mode(self, mode: str, persist: bool = True,
                       force: bool = False) -> bool:
        """直接设置播放模式（选项区按钮 / 控制台 `set mode` 共用）。

        - 歌词编辑器打开期间模式被锁定为「关闭」：非 force 调用直接拒绝
          （返回 False，选项区按钮同步禁用置灰）；
        - persist=False 供编辑器临时切换/恢复复用（不触发保存）。
        返回是否设置成功。
        """
        if self._play_mode_locked and not force:
            return False
        idx = next((i for i, (_, m) in enumerate(PLAY_MODES) if m == mode), 0)
        self.play_mode_index = idx
        self.play_mode = PLAY_MODES[idx][1]
        self.op.refresh_mode_buttons()
        if persist:
            self._schedule_config_save()
        return True

    def _set_global_mode(self, on: bool, persist: bool = True) -> None:
        """设置全局模式（V1.12.0）：列表/随机在全部已打开文件夹中执行。

        仅在「列表」「随机」模式下生效，其他模式选项区按钮置灰（值保留）。
        """
        self.global_mode = bool(on)
        self.op.refresh_global_buttons()
        if persist:
            self._schedule_config_save()

    def _lock_play_mode_single(self) -> None:
        """进入歌词编辑：临时锁定播放模式为「关闭」（仅一首，不写入配置）。"""
        if self._play_mode_locked:
            return
        self._play_mode_saved = self.play_mode
        self._play_mode_locked = True
        self._set_play_mode("single", persist=False, force=True)
        self.op.set_mode_buttons_state("disabled")
        self._set_edit_lock_buttons(True)   # 禁用切歌相关按钮（V1.8.5）

    def _unlock_play_mode(self) -> None:
        """退出歌词编辑：恢复锁定前的播放模式并恢复按钮可用。"""
        if not self._play_mode_locked:
            return
        self._play_mode_locked = False
        self._set_play_mode(self._play_mode_saved, persist=False, force=True)
        self.op.set_mode_buttons_state("normal")
        self._set_edit_lock_buttons(False)  # 恢复切歌相关按钮（V1.8.5）
        self._clear_status_hint()           # 若有残留提示，立即恢复状态栏

    # ==================================================================
    # 配置持久化（_internal/config/data.json）
    # ==================================================================

    def _collect_config(self) -> dict:
        """收集当前操作栏/播放模式/置顶配置。"""
        try:
            speed = round(float(self.op.speed_var.get()), 2)
        except Exception:
            speed = 1.0
        try:
            volume = int(round(float(self.op.vol_var.get())))
        except Exception:
            volume = 100
        try:
            pitch = int(round(float(self.op.pitch_var.get())))
        except Exception:
            pitch = 0
        return {
            "speed": speed,
            "pitch_fix": bool(self.engine.get_pitch_fix()),
            "pitch_shift": pitch,
            "volume": volume,
            "lrc_offset": round(float(self.lrc_offset or 0), 1),
            "balance": round(float(self.engine.get_balance()), 2),
            "gain": round(float(self.engine.get_gain()), 2),
            # 歌词编辑锁定期间不写临时模式（直接关窗口也保留用户原设置）
            "play_mode": (self._play_mode_saved
                          if self._play_mode_locked else self.play_mode),
            "global_mode": bool(self.global_mode),
            "play_seconds": int(self._played_seconds),
            "always_on_top": bool(self.always_on_top),
            "lyric_bar": self._lyric_bar_mode,
            "lyric_anchor": self._lyric_bar_anchor,
            "lyric_x": self._lyric_bar_x,
            "lyric_y": self._lyric_bar_y,
            "lyric_alpha": self._lyric_bar_alpha,
            "lyric_width": self._lyric_bar_width_pct,
            "lyric_font": self._lyric_bar_font_size,
            # 其他区开关（V1.14.0；开发者选项不持久化）
            "experimental": bool(self.experimental_enabled),
            "auto_translate": bool(self.auto_translate_enabled),
            "translate_engine": self.translate_engine,
            "auto_subtitle": bool(self.auto_subtitle_enabled),
            "translate_parallel": int(self.translate_parallel),
            # 主题（V1.15.3：重启后生效）
            "theme": self.theme_name,
            # 动画档位（V1.15.8：立即生效）
            "anim_mode": self.anim_mode,
            # 按钮皮肤开关（V1.15.15：立即生效）
            "btn_skin": bool(getattr(self, "btn_skin_enabled", True)),
        }

    def _collect_persist(self) -> dict:
        """收集完整持久化数据：配置 + 已加载文件夹 + 当前选中文件夹。"""
        data = {
            "config": self._collect_config(),
            "folders": [t.get("path") for t in self.folder_tabs],
            "active_folder": None,
            # 默认播放列表（V1.15.2）：只存路径，失效项也保留（用户可能只是暂时移走）
            "default_playlist": [it.get("path") for it in self.default_tab["items"]
                                 if it.get("path")],
        }
        if (self.active_folder_index is not None
                and 0 <= self.active_folder_index < len(self.folder_tabs)):
            data["active_folder"] = self.folder_tabs[
                self.active_folder_index].get("path")
        return data

    def _schedule_config_save(self) -> None:
        """改动即时保存（合并短时间内的多次改动；退出时 on_close 兜底）。

        V1.13.9：IPC 关闭期间不写配置（`_config_save_blocked`）。
        """
        if getattr(self, "_config_save_blocked", False):
            return
        if getattr(self, "_config_save_pending", False):
            return
        self._config_save_pending = True
        try:
            self.root.after(250, self._flush_config_save)
        except Exception:
            self._flush_config_save()

    def _flush_config_save(self) -> None:
        """把挂起的配置写入 data.json（幂等）。

        V1.13.9：IPC 关闭期间直接丢弃本次保存（不写盘）。
        """
        if not getattr(self, "_config_save_pending", False):
            return
        self._config_save_pending = False
        if getattr(self, "_config_save_blocked", False):
            return
        config_store.save(self._collect_persist())

    def _apply_config_values(self, cfg: dict) -> None:
        """把配置数值应用到引擎与 UI 控件（启动恢复 / 重置默认共用，不触发保存）。"""
        # 主题只记录选择并回显（真正生效需重启，V1.15.3）
        # V1.15.4：字段不完整/不存在的主题启动时已回退内置默认，这里也保持一致，
        # 避免下拉显示一个实际并未生效的主题。
        key = theme.resolve(cfg.get("theme") or theme.CURRENT)
        if theme.missing_fields(key):
            key = theme.CURRENT
        self.theme_name = key
        try:
            self.op.set_theme_display(self.theme_name)
        except Exception:
            pass

        try:
            v = float(cfg.get("speed", 1.0))
            v = max(0.1, min(3.0, v))
        except Exception:
            v = 1.0
        self.engine.set_speed(v)

        pf = bool(cfg.get("pitch_fix", False))
        self.engine.set_pitch_fix(pf)

        try:
            ps = int(round(float(cfg.get("pitch_shift", 0))))
        except Exception:
            ps = 0
        ps = max(-12, min(12, ps))
        self.engine.set_pitch_shift(ps)

        try:
            vol = int(round(float(cfg.get("volume", 100))))
        except Exception:
            vol = 100
        vol = max(0, min(100, vol))
        self.engine.set_volume(vol / 100.0)

        try:
            lo = round(float(cfg.get("lrc_offset", 0)), 1)
        except Exception:
            lo = 0.0
        lo = max(-60.0, min(60.0, lo))
        self.lrc_offset = lo

        try:
            bal = round(float(cfg.get("balance", 0.0)), 2)
        except Exception:
            bal = 0.0
        bal = max(-1.0, min(1.0, bal))
        self.engine.set_balance(bal)

        try:
            g = round(float(cfg.get("gain", 1.0)), 2)
        except Exception:
            g = 1.0
        g = max(0.0, min(2.0, g))
        self.engine.set_gain(g)

        # 歌词条参数（锚点 / 位置 / 透明度 / 默认宽度 / 字体大小）
        an = str(cfg.get("lyric_anchor", "c"))
        if an not in LYRIC_ANCHOR_FRAC:
            an = "c"
        self._set_lyric_bar_anchor(an, persist=False)
        try:
            lx = int(round(float(cfg.get("lyric_x", 0))))
        except Exception:
            lx = 0
        try:
            ly = int(round(float(cfg.get("lyric_y", 0))))
        except Exception:
            ly = 0
        self._set_lyric_bar_x(lx, persist=False)
        self._set_lyric_bar_y(ly, persist=False)
        try:
            la = int(round(float(cfg.get("lyric_alpha", 85))))
        except Exception:
            la = 85
        la = max(30, min(100, la))
        try:
            lw = int(round(float(cfg.get("lyric_width", 25))))
        except Exception:
            lw = 25
        lw = max(10, min(100, lw))
        try:
            lf = int(round(float(cfg.get("lyric_font", 18))))
        except Exception:
            lf = 18
        lf = max(12, min(30, lf))
        self._set_lyric_bar_alpha(la, persist=False)
        self._set_lyric_bar_width(lw, persist=False)
        self._set_lyric_bar_font_size(lf, persist=False)
        self._finalize_lyric_bar_width()   # 宽度/字号恢复后重算 X/Y 范围

        # 控件显示同步（操作区面板）
        self.op.apply_values(speed=v, pitch_fix=pf, pitch_shift=ps,
                             volume=vol, lrc_offset=lo, balance=bal, gain=g,
                             lyric_alpha=la, lyric_width=lw, lyric_font=lf)

        mode = str(cfg.get("play_mode", "loop_all"))
        idx = next((i for i, (_, m) in enumerate(PLAY_MODES) if m == mode), 0)
        self.play_mode_index = idx
        self.play_mode = PLAY_MODES[idx][1]
        self.op.refresh_mode_buttons()

        # 全局模式（V1.12.0）
        self.global_mode = bool(cfg.get("global_mode", False))
        self.op.refresh_global_buttons()

        # 累计播放秒数（V1.12.0：操作栏底部「已陪伴你 X 小时」）
        try:
            self._played_seconds = max(
                0.0, float(cfg.get("play_seconds", 0) or 0))
        except Exception:
            self._played_seconds = 0.0
        self._refresh_footer_info()

        # 置顶（直接设置，不走 _set_topmost 以免触发保存）
        top = bool(cfg.get("always_on_top", False))
        self.always_on_top = top
        self.root.attributes("-topmost", top)
        self.op.refresh_topmost_buttons()

        # 桌面歌词条模式（persist=False：不触发保存）
        self._set_lyric_bar_mode(str(cfg.get("lyric_bar", "off")),
                                  persist=False)

        # 其他区开关（V1.14.0；开发者选项不持久化，恒为关）
        self.experimental_enabled = bool(cfg.get("experimental", False))
        self.auto_translate_enabled = bool(cfg.get("auto_translate", False))
        eng = str(cfg.get("translate_engine", tran.DEFAULT_ENGINE))
        self.translate_engine = (eng if eng in tran.ENGINES
                                 else tran.DEFAULT_ENGINE)
        self.auto_subtitle_enabled = bool(cfg.get("auto_subtitle", False))
        try:
            self.translate_parallel = max(
                1, min(10, int(round(float(cfg.get("translate_parallel", 7))))))
        except Exception:
            self.translate_parallel = 7
        self.dev_options_enabled = False
        # 动画档位（V1.15.8：立即生效；默认全开）
        self.anim_mode = utils.set_anim_mode(
            cfg.get("anim_mode") or utils.ANIM_FULL)
        try:
            self.op.refresh_anim_buttons()
        except Exception:
            pass
        # 按钮皮肤开关（V1.15.15：立即生效；默认开）
        self._apply_btn_skin_enabled(bool(cfg.get("btn_skin", True)))
        self._sync_other_ui()

    def _load_persisted_state(self) -> None:
        """启动时读取 data.json：应用配置；计划恢复文件夹（后台自动扫描，跳过缺失）。"""
        data = config_store.load()
        self._apply_config_values(data.get("config") or {})
        self._restore_default_playlist(data.get("default_playlist") or [])
        self.root.after(0, self._restore_saved_folders)
        # V1.14.22：启动时若自动字幕已开启，静默检查并预下载缺失资源
        #（延迟 1.5s 让主界面/文件夹恢复先跑完；缺资源不弹窗，失败只状态栏提示）
        self.root.after(1500,
                        lambda: self._prefetch_subtitle_packages(silent=True))

    def _restore_saved_folders(self) -> None:
        """恢复上次打开的文件夹：逐个添加并后台扫描；不存在的跳过（不提示）。"""
        data = config_store.load()
        folders = data.get("folders") or []
        active = data.get("active_folder")
        added = False
        for fp in folders:
            if isinstance(fp, str) and os.path.isdir(fp):
                self._add_folder(fp)   # 内部已做存在性/重复检查
                added = True
        if not added:
            # 没有任何文件夹：若默认播放列表有内容，直接选中它（V1.15.2）
            if self.default_tab["items"]:
                self._select_default_list()
            return
        # 恢复上次选中：优先 active_folder（若仍在列表），否则选中第一个
        if isinstance(active, str) and active:
            key = os.path.normcase(os.path.abspath(active))
            for i, tab in enumerate(self.folder_tabs):
                if os.path.normcase(os.path.abspath(
                        tab.get("path") or "")) == key:
                    self._select_folder_by_index(i)
                    return
        if self.folder_tabs:
            self._select_folder_by_index(0)

    def _restore_default_playlist(self, paths: list) -> None:
        """启动时恢复「默认播放列表」（V1.15.2）：只收字符串路径并去重。"""
        items = self.default_tab["items"]
        items.clear()
        seen: set[str] = set()
        for path in paths:
            if not isinstance(path, str) or not path:
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            items.append(self._make_default_item(path))
        self._check_default_missing()
        self._refresh_folder_list()
        self._refresh_song_list()

    # ==================================================================
    # 重置：清除配置 / 文件夹 / 播放与插播状态（文件不删除）
    # ==================================================================

    def _toggle_reset(self) -> None:
        """点「重置应用」：全窗口危险配色弹窗（确认需点 2 次，V1.12.16）。"""
        if self._dialog_open:
            return
        ans = self.show_dialog(
            "重置所有设置",
            "所有配置和打开的文件夹都会被清除\n（文件不会被删除）\n\n是否继续？",
            kind="danger",
            buttons=(("重置", "reset"), ("取消", "cancel")),
            confirm_twice=True)
        if ans == "reset":
            self._do_reset_all()

    def _do_reset_all(self) -> None:
        """执行重置：清除配置、文件夹、当前播放/插播状态（不删除文件）。"""
        # 歌词编辑器锁定中先解除（避免退出编辑器时回写旧模式覆盖重置结果）
        try:
            self._unlock_play_mode()
        except Exception:
            pass
        # 关闭歌词浮层
        if self._lyric_overlay is not None:
            try:
                self._close_lyric_overlay()
            except Exception:
                pass
        # 停止播放并清空当前播放上下文
        try:
            self.engine.stop()
        except Exception:
            pass
        self.audio_path = None
        self.lrc_path = None
        self.duration = None
        self.lrc_lines.clear()
        self.lrc_times.clear()
        self.lrc_trans_lines.clear()
        self.lrc_trans_times.clear()
        self._cur_trans_text = ""
        self.current_lrc_index = -1
        self._reset_playback_state()
        self._refresh_lyric_display()
        self._update_info()   # 信息行 + 窗口标题回默认（V1.11.1）
        self._clear_song_info()
        self._show_default_cover()
        # 清空插播
        self.interlude_items.clear()
        self._refresh_interlude_list()
        self._reset_clear_button()
        # 清空文件夹（中止扫描）
        self.folder_tabs.clear()
        self.active_folder_index = None
        self.active_is_default = False
        self.default_tab["items"].clear()   # 默认播放列表一并清空（V1.15.2）
        self.audio_root = None
        self.audio_items = []
        self.current_song_index = None
        self.viewed_song_index = None
        self._folder_scan_gen.clear()
        self._refresh_folder_list()
        self._refresh_song_list()
        self._update_songlist_title()
        self._refresh_il_buttons()
        self._update_controls_state()
        # 配置恢复默认并持久化（文件夹已空；IPC 关闭期间不写盘，V1.13.9）
        self._apply_default_config()
        if not getattr(self, "_config_save_blocked", False):
            config_store.save(self._collect_persist())
        self._refresh_status_bar()
        self._prog_var.set("已重置")

    def _apply_default_config(self) -> None:
        """把操作栏/模式/置顶恢复为默认值。"""
        self._apply_config_values(config_store.DEFAULTS.get("config") or {})

    # ==================================================================
    # 置顶
    # ==================================================================

    def _set_topmost(self, on: bool) -> None:
        """设置窗口置顶状态（选项区按钮 / 控制台共用入口）。

        全屏时 Windows 会自动置顶；这里把"用户主动改过置顶"记为标记，
        供退出全屏时决定是否保留（避免被还原成进入全屏前的旧状态）。
        """
        self.always_on_top = bool(on)
        self.root.attributes("-topmost", self.always_on_top)
        self.op.refresh_topmost_buttons()
        if bool(self.root.attributes("-fullscreen")):
            self._topmost_edited_in_fullscreen = True
        self._schedule_config_save()

    # ==================================================================
    # 播放状态
    # ==================================================================

    def _reset_playback_state(self) -> None:
        """重置播放状态到「停止」。"""
        self.is_playing = False
        self.is_paused = False
        self.base_time = 0.0
        self.play_started_at = None
        self.user_seeking = False
        self.seek_var.set(0.0)
        self._set_time_display(0.0)
        self._highlight_line(-1)
        self._sync_translation(0.0)   # 回到起点：翻译按独立时间轴重新定位
        self.play_pause_btn.config(text="播放")

    def _current_time(self) -> float:
        """根据播放状态计算当前播放位置（秒）。"""
        if not self.is_playing:
            return 0.0
        if self.is_paused:
            return self.base_time
        # sounddevice 后端：位置由引擎按倍速真实推进
        if self.engine.backend == "sounddevice":
            pos = self.engine.get_position()
            if pos is not None:
                return max(0.0, pos)
        if self.play_started_at is None:
            return 0.0
        return max(0.0, time.monotonic() - self.play_started_at)

    # ==================================================================
    # 歌词同步
    # ==================================================================

    def _sync_lyrics(self, current_time: float) -> None:
        """根据当前播放时间更新高亮歌词行（考虑歌词偏移）。"""
        if not self.lrc_times:
            # 无主歌词时间轴时，翻译仍按独立时间轴推进（V1.12.0）
            self._sync_translation(current_time)
            return
        lookup = current_time - self.lrc_offset / 100  # 正值偏移 → 歌词延后
        index = bisect_right(self.lrc_times, lookup) - 1
        if index != self.current_lrc_index:
            self.current_lrc_index = index
            self._highlight_line(index)
            self._update_info()
        # 翻译行是独立时间轴（V1.12.0）：放在歌词更新之后，避免被覆盖
        self._sync_translation(current_time)

    def _highlight_line(self, index: int) -> None:
        """高亮指定索引的歌词行，并同步歌词浮层与桌面歌词条。

        翻译行不在此处理（V1.12.0）：由 `_sync_lyrics` 按独立时间轴统一同步。
        """
        if not self.lrc_lines:
            self.now_line_var.set(
                "未加载歌词" if self.lrc_path is None else "未找到时间轴歌词")
            self._cur_trans_text = ""
            self.trans_line_var.set("")
            self._update_lyric_overlay()
            self._update_lyric_bar()
            return
        if index < 0:
            self.now_line_var.set(self.lrc_lines[0][1])
            self._update_lyric_overlay()
            self._update_lyric_bar()
            return
        if index >= len(self.lrc_lines):
            self._update_lyric_overlay()
            self._update_lyric_bar()
            return
        self.now_line_var.set(self.lrc_lines[index][1])
        self._update_lyric_overlay()
        self._update_lyric_bar()

    def _sync_translation(self, current_time: float | None = None) -> None:
        """按**独立时间轴**同步翻译行（V1.12.0；V1.11.1 增加「下一句」补位）。

        主歌词与翻译分别解析、互不依赖：以「当前播放时间扣除歌词偏移」在
        翻译时间轴上二分取最近一条，该翻译从自身时间戳起一直显示到下一
        条翻译为止。**无翻译时段**（首条翻译之前 / 整首无翻译 / 命中
        `[tr mm:ss.xxx]` 后方无内容的空行）改为显示**下一句主歌词**作为
        占位提示；末句之后没有下一句则不显示（V1.11.1）。
        主界面、浮层与复制均**不带**任何前缀（V1.12.12 起移除「译：」）。
        仅在显示内容或占位状态变化时刷新控件，避免每帧重绘。
        """
        if current_time is None:
            current_time = self._current_time()
        lookup = current_time - self.lrc_offset / 100
        text = ""
        if self.lrc_trans_times:
            idx = bisect_right(self.lrc_trans_times, lookup) - 1
            if idx >= 0:
                text = self.lrc_trans_lines[idx][1]
        placeholder = False
        if not text.strip():
            # 无翻译 → 以「下一句歌词」占位（V1.11.1）
            text = self._next_stem_text(lookup)
            placeholder = bool(text)
        if (text == self._cur_trans_text
                and placeholder == self._cur_trans_is_placeholder):
            return
        self._cur_trans_text = text
        self._cur_trans_is_placeholder = placeholder
        # 主界面直接显示正文（V1.12.12 起不再加「译：」前缀）
        self.trans_line_var.set(text)
        # 浮层同样不带前缀；复制用 _cur_trans_text（纯正文）
        # 无翻译/占位时浮层隐藏该行（V1.11.3）
        self._set_overlay_translation(text, placeholder)

    # ------------------------------------------------------------------
    # 歌词「主干句」辅助（V1.11.1：整句复制 / 下一句补位 / 浮层双击跳转）
    # ------------------------------------------------------------------

    def _stem_group_index(self, line_index: int) -> int:
        """返回主歌词行所属的「主干分组」索引（逐字中间态归入其所属组）。"""
        if not self.lrc_lines:
            return -1
        stem = self._build_lyric_stem(self.lrc_lines)
        if not stem:
            return -1
        cur = min(max(line_index, 0), len(self.lrc_lines) - 1)
        g = bisect_right(stem, cur) - 1
        if cur not in stem:
            g += 1   # 逐字中间态属于下一个主干分组
        return g

    def _current_stem_text(self) -> str:
        """当前正在唱的主干歌词整句（逐字中间态时取完整句，V1.11.1）。"""
        if not self.lrc_lines:
            return ""
        stem = self._build_lyric_stem(self.lrc_lines)
        if not stem:
            return ""
        cur = self.current_lrc_index if self.current_lrc_index >= 0 else 0
        g = min(max(self._stem_group_index(cur), 0), len(stem) - 1)
        return self.lrc_lines[stem[g]][1].strip()

    def _next_stem_text(self, lookup: float) -> str:
        """取「下一句」主干歌词文本；末句之后返回空串（V1.11.1）。"""
        if not self.lrc_lines:
            return ""
        stem = self._build_lyric_stem(self.lrc_lines)
        if not stem:
            return ""
        cur = bisect_right(self.lrc_times, lookup) - 1
        if cur < 0:
            g = 0        # 尚未唱到首句：下一句即第一句主干
        else:
            g = self._stem_group_index(cur) + 1
        if g < 0 or g >= len(stem):
            return ""
        return self.lrc_lines[stem[g]][1].strip()

    # ==================================================================
    # 全窗口歌词浮层（点击封面打开）
    # ==================================================================

    def _open_lyric_overlay(self, _event: tk.Event | None = None) -> None:
        """点击专辑封面：打开全窗口歌词浮层。"""
        if self._lyric_overlay is not None or not self.audio_path:
            return
        self._build_lyric_overlay()
        self._refresh_overlay_header()
        self._update_lyric_overlay()
        slide_in(self.root, self._lyric_overlay)   # 进场动画（V1.15.7）

    def _build_lyric_overlay(self) -> None:
        """构建全窗口浮层：左栏放大封面+歌曲信息，右栏七行歌词。"""
        overlay = tk.Frame(self.root, bg=BG_COLOR)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.lift()
        self._lyric_overlay = overlay

        # 左上角返回按钮（小正方形、与背景同色、FLAT）；不用皮肤（V1.15.13）
        close_btn = SkinButton(
            overlay, text="↓", command=self._close_lyric_overlay,
            no_skin=True,
            bg=BG_COLOR, fg=FG_COLOR, font=self.button_font_sm,
            activebackground=BG_COLOR, activeforeground=ACCENT_COLOR,
            relief="flat", bd=0, highlightthickness=0, padx=6, pady=3)
        close_btn.place(x=10, y=10)

        # 左右两栏定宽占比 9:11（uniform 保证严格比例，内容不会顶开布局）
        overlay.columnconfigure(0, weight=9, uniform="ovl")
        overlay.columnconfigure(1, weight=11, uniform="ovl")
        overlay.rowconfigure(0, weight=1)

        # ---- 左栏：内容垂直居中 ----
        left = tk.Frame(overlay, bg=BG_COLOR)
        left.grid(row=0, column=0, sticky="nsew")

        tk.Frame(left, bg=BG_COLOR).pack(expand=True)  # 顶部弹性（垂直居中）

        self._overlay_cover_label = tk.Label(
            left, bg=BG_COLOR, fg=FG_COLOR, text="专辑封面",
            font=self.list_font)
        self._overlay_cover_label.pack(anchor="s", pady=(0, 16))
        # 点击封面 → 全屏展示（忽略透明边、按原比例；V1.12.7）
        self._overlay_cover_label.bind(
            "<Button-1>", self._show_cover_fullscreen)

        self._overlay_name_var = tk.StringVar(value="")
        self._overlay_name_label = tk.Label(
            left, textvariable=self._overlay_name_var, bg=BG_COLOR,
            fg=FG_COLOR, font=self.overlay_name_font,
            anchor="center", justify="center")
        self._overlay_name_label.pack()

        self._overlay_artist_var = tk.StringVar(value="")
        self._overlay_artist_label = tk.Label(
            left, textvariable=self._overlay_artist_var, bg=BG_COLOR,
            fg=ACCENT_COLOR, font=self.overlay_artist_font,
            anchor="center", justify="center")
        self._overlay_artist_label.pack(pady=(6, 0))

        # 初始换行宽度（不依赖 Configure 事件，保证首次显示即生效）
        init_wrap = max(80, int(self.root.winfo_width() * 9 / 20) - 60)
        self._overlay_name_label.config(wraplength=init_wrap)
        self._overlay_artist_label.config(wraplength=init_wrap)

        tk.Frame(left, bg=BG_COLOR).pack(expand=True)  # 底部弹性（垂直居中）

        # ---- 右栏：歌词（行数随窗口高度动态变化，中间为当前行大字）----
        right = tk.Frame(overlay, bg=BG_COLOR)
        # 右栏整体左移（V1.12.9）：用 place 精确定位——左栏控件位置不变；
        # 注意不能靠子控件负 x 溢出：Windows 会裁剪超出父窗口的部分（会截掉
        # 按钮左侧的「[」，V1.12.10 修正），因此左移放在右栏自身。
        right.place(relx=0.45, y=0, relheight=1,
                    x=-self._overlay_lyric_shift(), relwidth=0.55)

        tk.Frame(right, bg=BG_COLOR).pack(expand=True)  # 顶部弹性空间
        self._overlay_lyric_frame = tk.Frame(right, bg=BG_COLOR)
        self._overlay_lyric_frame.pack(fill="x")
        tk.Frame(right, bg=BG_COLOR).pack(expand=True)  # 底部弹性空间

        self._overlay_lyric_wrap = self._overlay_lyric_wrap_width(
            self.root.winfo_width())
        self._overlay_lyric_vars = []
        self._overlay_lyric_labels = []
        self._overlay_row_count = 0
        self._overlay_rows_timer = None
        # 翻译行（V1.11.0）：位于当前（中间）行下方，固定占位
        self._overlay_trans_var: tk.StringVar | None = tk.StringVar(value="")
        self._overlay_trans_label: tk.Label | None = None
        # 初次按当前窗口高度决定行数
        self._rebuild_overlay_lyric_rows(
            self._overlay_target_row_count(
                max(self.root.winfo_height(),
                    self.root.winfo_screenheight() // 2)))

        # 浮层尺寸变化时更新换行宽度并按高度调整行数（防抖）
        overlay.bind("<Configure>", self._on_overlay_configure)
        # 后创建的两栏 Frame 会盖住先创建的返回按钮，必须提升到最上层
        close_btn.lift()

        # 窗口最底部：3px 色块式进度条（仅 ACCENT 色块，无底槽；V1.12.11）
        self._overlay_progress_bar = tk.Frame(
            overlay, bg=ACCENT_COLOR, height=self._px(3))
        self._overlay_progress_bar.place(x=0, rely=1.0, anchor="sw",
                                        relwidth=0.0)
        self._overlay_progress_frac = -1.0
        self._update_overlay_progress()

        # 鼠标无操作 3s 后自动隐藏光标与跳转按钮（V1.12.13）
        self._bind_overlay_idle_events()
        self._schedule_overlay_idle_hide()

    def _bind_overlay_idle_events(self) -> None:
        """绑定鼠标活动事件（V1.12.13）。

        绑在 root 上：Tk 的默认 bindtags 中顶层窗口在子控件之后，
        子控件的 `<Motion>` 等事件仍会到达 root 级绑定。
        """
        if self._overlay_event_binds:
            return
        for seq in ("<Motion>", "<ButtonPress>", "<ButtonRelease>",
                    "<MouseWheel>", "<TouchpadScroll>", "<Enter>"):
            try:
                bid = self.root.bind(seq, self._on_overlay_activity, add="+")
                self._overlay_event_binds.append((seq, bid))
            except tk.TclError:
                pass

    def _unbind_overlay_idle_events(self) -> None:
        """解绑鼠标活动事件（V1.12.13）。"""
        for seq, bid in self._overlay_event_binds:
            try:
                self.root.unbind(seq, bid)
            except Exception:
                pass
        self._overlay_event_binds = []

    def _schedule_overlay_idle_hide(self) -> None:
        """重置空闲计时器（V1.12.13）。"""
        if self._lyric_overlay is None:
            return
        self._cancel_overlay_idle_hide()
        try:
            self._overlay_idle_timer = self.root.after(
                OVERLAY_IDLE_HIDE_MS, self._on_overlay_idle_hide)
        except tk.TclError:
            self._overlay_idle_timer = None

    def _cancel_overlay_idle_hide(self) -> None:
        """取消空闲计时器（V1.12.13）。"""
        timer = self._overlay_idle_timer
        self._overlay_idle_timer = None
        if timer is not None:
            try:
                self.root.after_cancel(timer)
            except Exception:
                pass

    def _on_overlay_activity(self, _event: tk.Event | None = None) -> None:
        """鼠标有任何活动：恢复光标并重新计时（V1.12.13）。"""
        if self._lyric_overlay is None:
            return
        self._set_overlay_cursor(False)
        self._schedule_overlay_idle_hide()

    def _on_overlay_idle_hide(self) -> None:
        """空闲超时：隐藏光标并收起跳转按钮（V1.12.13）。"""
        self._overlay_idle_timer = None
        if self._lyric_overlay is None:
            return
        # 光标不会离开控件，不会触发 <Leave>，需主动收起悬停行的时间按钮
        self._overlay_hover_row = None
        for lbl in getattr(self, "_overlay_time_labels", []):
            try:
                lbl.configure(text="")
            except tk.TclError:
                pass
        self._set_overlay_cursor(True)

    def _set_overlay_cursor(self, hidden: bool) -> None:
        """隐藏/恢复浮层内所有控件的光标（V1.12.13）。

        光标由最内层控件决定，因此需递归设置每个子控件；隐藏前先记录
        各自的 cursor 取值，恢复时原样写回。
        """
        overlay = self._lyric_overlay
        if overlay is None:
            return
        if hidden:
            if self._overlay_cursor_hidden:
                return
            saved: list[tuple[tk.Misc, str]] = []
            stack = [overlay]
            while stack:
                widget = stack.pop()
                try:
                    saved.append((widget, str(widget.cget("cursor"))))
                    widget.configure(cursor="none")
                except (tk.TclError, ValueError):
                    pass
                try:
                    stack.extend(widget.winfo_children())
                except tk.TclError:
                    pass
            self._overlay_cursor_saved = saved
            self._overlay_cursor_hidden = True
            return
        if not self._overlay_cursor_hidden:
            return
        for widget, cursor in self._overlay_cursor_saved:
            try:
                widget.configure(cursor=cursor or "")
            except tk.TclError:
                pass
        self._overlay_cursor_saved = []
        self._overlay_cursor_hidden = False

    def _update_overlay_progress(self) -> None:
        """更新浮层底部进度块宽度（V1.12.11，仅展示不交互）。"""
        bar = self._overlay_progress_bar
        if bar is None or self._lyric_overlay is None:
            return
        duration = self.duration or 0.0
        if duration <= 0:
            frac = 0.0
        else:
            frac = max(0.0, min(1.0, self._current_time() / duration))
        if abs(frac - self._overlay_progress_frac) < 0.0005:
            return        # 变化很小就不重排，避免每帧刷新
        self._overlay_progress_frac = frac
        try:
            bar.place_configure(relwidth=frac)
        except tk.TclError:
            pass

    def _overlay_target_row_count(self, height: int) -> int:
        """按窗口高度估算可显示的歌词行数（奇数、中间为当前行、最少 3 行）。"""
        try:
            small_ls = int(self.overlay_lyric_small_font.metrics("linespace"))
            big_ls = int(self.overlay_lyric_big_font.metrics("linespace"))
        except Exception:
            small_ls, big_ls = 20, 34
        row_small = max(1, small_ls + 12)     # 小字行高 + 上下 pady(6+6)
        middle_row = max(1, big_ls + 20)      # 中间大字行高 + 上下 pady(10+10)
        try:
            trans_ls = int(self.overlay_trans_font.metrics("linespace"))
        except Exception:
            trans_ls = 22
        # 上下留边距 + 翻译行高度（V1.11.0：当前行下方常驻占位）
        avail = max(60, int(height) - 48 - (trans_ls + 6))
        n = 1 + int(max(0, avail - middle_row) // row_small)
        if n % 2 == 0:
            n -= 1
        return max(3, n - 4)

    def _overlay_lyric_shift(self) -> int:
        """浮层歌词区相对右栏整体左移的像素量（V1.12.9）。

        两栏 9:11 的列宽与左栏控件位置保持不变，仅歌词区（含跳转按钮列）
        向左平移，使其更靠近左侧封面。
        """
        return self._px(24)

    def _overlay_time_btn_width(self) -> int:
        """浮层行左侧预留时间按钮的像素宽（V1.12.5；与行内 Label 一致）。"""
        try:
            font = self.overlay_lyric_small_font
            width = max(int(font.measure("0")) * 9,
                        int(font.measure("[88:88] ▶")))
        except Exception:
            width = 0
        return width if width > 0 else self._px(84)

    def _overlay_lyric_wrap_width(self, width: int) -> int:
        """浮层歌词最大换行宽度（V1.12.3）。

        右栏占窗口宽 11/20；行 Frame 左右各 24px 内边距；行内左侧还有
        预留的时间按钮（Label `width=9` 字符）——三者均需扣除，否则文字
        会顶出右栏右侧（旧实现漏扣按钮宽）。
        """
        btn_w = self._overlay_time_btn_width()
        return max(80, int(int(width) * 11 / 20) - 16 - btn_w - 6)

    def _rebuild_overlay_lyric_rows(self, count: int) -> None:
        """重建浮层歌词行（行数变化时调用）：中间行大字，其余小字。

        V1.12.0：每行 = [左侧时间跳转按钮（预留宽度，悬停该行才显示）]
        + [歌词文本 Label]。
        """
        frame = getattr(self, "_overlay_lyric_frame", None)
        if frame is None:
            return
        for child in frame.winfo_children():
            child.destroy()
        self._overlay_lyric_vars = []
        self._overlay_lyric_labels = []
        self._overlay_lyric_rows = []
        self._overlay_time_labels = []
        self._overlay_hover_row = None      # 当前悬停行（V1.12.1）
        self._overlay_row_count = count
        middle = count // 2
        wrap = getattr(self, "_overlay_lyric_wrap", 0) or \
            self._overlay_lyric_wrap_width(self.root.winfo_width())
        for i in range(count):
            is_middle = (i == middle)
            row = tk.Frame(frame, bg=BG_COLOR)
            row.pack(fill="x", padx=8,
                     pady=(10, 10) if is_middle else 6)
            # 左侧时间跳转按钮（像素定宽容器，悬停显示「[mm:ss] ▶」；V1.12.0/1.12.5）
            # 用 Frame 固定像素宽而非 Label 的字符宽，才能与翻译行的左缩进精确对齐
            btn_box = tk.Frame(
                row, bg=BG_COLOR, width=self._overlay_time_btn_width(),
                height=int(self.overlay_lyric_small_font.metrics("linespace")))
            btn_box.pack(side="left")
            btn_box.pack_propagate(False)
            t_lbl = tk.Label(
                btn_box, text="", bg=BG_COLOR, fg=ACCENT_COLOR,
                font=self.overlay_lyric_small_font,
                anchor="w", justify="left", cursor="hand2")
            t_lbl.pack(side="left", fill="y")   # 自然宽度 + 靠左，文字不居中
            var = tk.StringVar(value="")
            lbl = tk.Label(
                row, textvariable=var, bg=BG_COLOR,
                fg=ACCENT_COLOR if is_middle else FG_COLOR,
                font=(self.overlay_lyric_big_font if is_middle
                      else self.overlay_lyric_small_font),
                anchor="w", justify="left", wraplength=wrap)
            lbl.pack(side="left", fill="x", expand=True)
            # 悬停该行显示时间按钮 / 离开隐藏；点击按钮跳转（V1.12.0）
            for w in (row, btn_box, t_lbl, lbl):
                w.bind("<Enter>",
                       lambda e, idx=i: self._on_overlay_row_hover(idx, True))
                w.bind("<Leave>",
                       lambda e, idx=i: self._on_overlay_row_hover(idx, False))
            t_lbl.bind("<Button-1>",
                       lambda e, idx=i: self._jump_overlay_row(idx))
            self._overlay_lyric_vars.append(var)
            self._overlay_lyric_labels.append(lbl)
            self._overlay_lyric_rows.append(row)
            self._overlay_time_labels.append(t_lbl)
            if is_middle:
                # 当前行下方：翻译行（V1.11.0；V1.11.3 无翻译时隐藏该行）
                if getattr(self, "_overlay_trans_var", None) is None:
                    self._overlay_trans_var = tk.StringVar(value="")
                self._overlay_trans_label = tk.Label(
                    frame, textvariable=self._overlay_trans_var,
                    bg=BG_COLOR, fg=TRANSLATION_COLOR,
                    font=self.overlay_trans_font,
                    anchor="w", justify="left", wraplength=wrap)
                # 只在有真实翻译时 pack（无翻译/占位不占空间，V1.11.3）
                if (self._cur_trans_text.strip()
                        and not self._cur_trans_is_placeholder):
                    # 左侧额外缩进时间按钮宽：翻译文字与歌词文字左对齐（V1.12.5）
                    self._overlay_trans_label.pack(
                        fill="x",
                        padx=(8 + self._overlay_time_btn_width(), 8),
                        pady=(0, 6))

    def _overlay_row_stem_line(self,
                              row_index: int) -> tuple[int, float] | None:
        """浮层第 row_index 行对应的主歌词行索引与时间（无则 None；V1.12.0）。"""
        if not self.lrc_lines:
            return None
        vars_ = getattr(self, "_overlay_lyric_vars", [])
        if not vars_:
            return None
        middle = len(vars_) // 2
        cur = self.current_lrc_index if self.current_lrc_index >= 0 else 0
        cur = min(max(cur, 0), len(self.lrc_lines) - 1)
        stem = self._build_lyric_stem(self.lrc_lines)
        if not stem:
            return None
        g = bisect_right(stem, cur) - 1
        if cur not in stem:
            g += 1   # 与 _update_lyric_overlay 的分组定位保持一致
        target = g + (row_index - middle)
        if not (0 <= target < len(stem)):
            return None
        # 组首行 = 上一个主干项 + 1（第一个组从 0 开始）：逐字歌词时即为
        # 该句第一个字所在行，跳转/显示均取「该行开头」而非末字时间（V1.12.3）
        start_line = (stem[target - 1] + 1) if target > 0 else 0
        return start_line, self.lrc_lines[start_line][0]

    def _show_overlay_time_hint(self, row_index: int) -> None:
        """显示某行左侧的时间按钮「[mm:ss] ▶」（V1.12.0；V1.12.1 改格式）。"""
        labels = getattr(self, "_overlay_time_labels", [])
        if not (0 <= row_index < len(labels)):
            return
        info = self._overlay_row_stem_line(row_index)
        text = f"[{format_time(info[1])}] ▶" if info else ""
        try:
            labels[row_index].config(text=text)
        except tk.TclError:
            pass

    def _refresh_overlay_time_hint(self) -> None:
        """悬停行的时间随歌词滚动/跳转实时刷新（V1.12.1）。

        原实现在悬停瞬间写入一次文本，跳转或歌词滚动后仍显示旧时间；
        现由 `_update_lyric_overlay` 末尾调用本方法重算悬停行文本。
        """
        row = getattr(self, "_overlay_hover_row", None)
        if row is not None:
            self._show_overlay_time_hint(row)

    def _on_overlay_row_hover(self, row_index: int, show: bool) -> None:
        """悬停某行歌词：显示/隐藏左侧时间按钮（V1.12.0）。"""
        if show:
            self._overlay_hover_row = row_index
            self._show_overlay_time_hint(row_index)
            return
        # 延迟判断：指针在行内子控件间移动会触发 Leave，需确认已真正离开
        self.root.after_idle(
            lambda idx=row_index: self._clear_overlay_time_hint_unless_inside(idx))

    def _clear_overlay_time_hint_unless_inside(self, row_index: int) -> None:
        """指针真正离开该行时清空时间按钮（V1.12.0）。"""
        rows = getattr(self, "_overlay_lyric_rows", [])
        if not (0 <= row_index < len(rows)):
            return
        try:
            widget = self.root.winfo_containing(
                self.root.winfo_pointerx(), self.root.winfo_pointery())
        except tk.TclError:
            widget = None
        node = widget
        while node is not None:
            if node == rows[row_index]:
                return   # 指针仍在该行（含子控件）内
            node = getattr(node, "master", None)
        labels = getattr(self, "_overlay_time_labels", [])
        if 0 <= row_index < len(labels):
            try:
                labels[row_index].config(text="")
            except tk.TclError:
                pass
        if getattr(self, "_overlay_hover_row", None) == row_index:
            self._overlay_hover_row = None

    def _jump_overlay_row(self, row_index: int) -> None:
        """点击浮层行左侧「【时间】▶」：跳转到该行开头（保持播放/暂停状态）。"""
        if self.duration is None:
            return
        info = self._overlay_row_stem_line(row_index)
        if info is None:
            return
        line_index, line_time = info
        # 偏移补偿：歌词行在 t = line_time + offset/100 时显示
        start = line_time + self.lrc_offset / 100
        self._seek_to(max(0.0, min(start, self.duration)))
        target = float(self.seek_var.get())
        self._set_time_display(target)
        self._sync_lyrics(target)

    def _show_cover_fullscreen(self, _event: tk.Event | None = None) -> None:
        """点击浮层封面：在浮层上叠加全屏 frame 展示封面（V1.12.7）。

        自动缩放：忽略四周透明像素（含边角零星非透明点，见
        `cover_utils._cover_content_bbox`）后按**原比例**等比缩放到窗口内，
        允许放大；背景使用程序主背景色（V1.12.8）；点击任意处或按 Esc 关闭。
        """
        if self._lyric_overlay is None or self._cover_fullscreen is not None:
            return
        data = extract_cover_art(self.audio_path) if self.audio_path else None
        if not data:
            self._hint_status("当前歌曲无封面", kind="warning")
            return
        avail_w = max(80, self.root.winfo_width())
        avail_h = max(80, self.root.winfo_height())
        photo = cover_to_fill_image(data, avail_w, avail_h)
        if photo is None:
            self._hint_status("封面加载失败", kind="error")
            return
        frame = tk.Frame(self._lyric_overlay, bg=BG_COLOR)
        frame.place(x=0, y=0, relwidth=1, relheight=1)
        frame.lift()
        lbl = tk.Label(frame, image=photo, bg=BG_COLOR, bd=0)
        lbl.place(relx=0.5, rely=0.5, anchor="center")
        self._cover_fullscreen = frame
        self._cover_fullscreen_photo = photo
        for widget in (frame, lbl):
            widget.bind(
                "<Button-1>",
                lambda e: (self._close_cover_fullscreen(), "break")[1])
        try:
            self._cover_esc_bind = self.root.bind(
                "<Escape>",
                lambda e: (self._close_cover_fullscreen(), "break")[1],
                add="+")
        except tk.TclError:
            self._cover_esc_bind = None
        slide_in(self.root, frame)        # 进场动画（V1.15.7）

    def _close_cover_fullscreen(self) -> None:
        """关闭全屏封面并清理引用（V1.12.7，幂等）。"""
        if self._cover_esc_bind:
            try:
                self.root.unbind("<Escape>", self._cover_esc_bind)
            except tk.TclError:
                pass
        self._cover_esc_bind = None
        frame = self._cover_fullscreen
        self._cover_fullscreen = None
        self._cover_fullscreen_photo = None
        if frame is not None:
            def _destroy_cover() -> None:
                try:
                    frame.destroy()
                except tk.TclError:
                    pass

            slide_out(self.root, frame, on_done=_destroy_cover)   # 退场动画（V1.15.7）

    def _on_overlay_configure(self, event: tk.Event) -> None:
        """浮层尺寸变化：更新换行宽度，并按高度防抖调整歌词行数。"""
        left_wrap = max(80, int(event.width * 9 / 20) - 60)
        lyric_wrap = self._overlay_lyric_wrap_width(event.width)
        self._overlay_lyric_wrap = lyric_wrap
        if hasattr(self, "_overlay_name_label"):
            self._overlay_name_label.config(wraplength=left_wrap)
            self._overlay_artist_label.config(wraplength=left_wrap)
        for lbl in getattr(self, "_overlay_lyric_labels", []):
            lbl.config(wraplength=lyric_wrap)
        # 行数随高度变化：防抖 200ms 后重建，避免拖动窗口时频繁重建闪烁
        timer = getattr(self, "_overlay_rows_timer", None)
        if timer:
            try:
                self.root.after_cancel(timer)
            except Exception:
                pass
        height = event.height
        self._overlay_rows_timer = self.root.after(
            200, lambda: self._apply_overlay_rows(height))

    def _apply_overlay_rows(self, height: int) -> None:
        """按高度计算目标行数；若变化则重建歌词行并刷新内容。"""
        self._overlay_rows_timer = None
        if self._lyric_overlay is None:
            return
        count = self._overlay_target_row_count(height)
        if count == getattr(self, "_overlay_row_count", 0):
            return
        self._rebuild_overlay_lyric_rows(count)
        self._update_lyric_overlay()

    def _close_lyric_overlay(self) -> None:
        """关闭歌词浮层：先播退场动画（下滑+渐隐），播完再销毁（V1.15.7）。"""
        if self._lyric_overlay is None:
            return
        self._close_cover_fullscreen()   # 先关全屏封面（V1.12.7）
        self._cancel_overlay_idle_hide()          # 停空闲计时（V1.12.13）
        self._set_overlay_cursor(False)           # 恢复光标（V1.12.13）
        self._unbind_overlay_idle_events()        # 解绑鼠标事件（V1.12.13）
        timer = getattr(self, "_overlay_rows_timer", None)
        if timer:
            try:
                self.root.after_cancel(timer)
            except Exception:
                pass
            self._overlay_rows_timer = None
        overlay = self._lyric_overlay
        self._lyric_overlay = None
        self._overlay_cover_photo = None
        self._overlay_lyric_vars = []
        self._overlay_lyric_labels = []
        self._overlay_lyric_rows = []
        self._overlay_time_labels = []
        self._overlay_hover_row = None
        self._overlay_lyric_frame = None
        self._overlay_row_count = 0
        self._overlay_progress_bar = None
        self._overlay_progress_frac = -1.0
        self._overlay_trans_label = None
        self._overlay_trans_var = None

        def _destroy_overlay() -> None:
            try:
                overlay.destroy()
            except tk.TclError:
                pass

        slide_out(self.root, overlay, on_done=_destroy_overlay)   # 退场动画

    def _refresh_overlay_header(self) -> None:
        """刷新浮层左栏：放大封面、歌曲名、歌手名。"""
        if self._lyric_overlay is None:
            return
        path = self.audio_path
        if not path:
            return
        # 封面（按窗口高度与左栏宽度动态放大，避免溢出）
        left_w = int(self.root.winfo_width() * 9 / 20)
        size = max(120, min(420, self.root.winfo_height() - 260, left_w - 40))
        data = extract_cover_art(path)
        photo = cover_to_tk_image(data, size) if data else None
        if photo:
            self._overlay_cover_photo = photo
            self._overlay_cover_label.config(image=photo, text="")
        else:
            self._overlay_cover_photo = None
            self._overlay_cover_label.config(image="", text="无封面")
        # 歌曲名（去扩展名）与歌手名
        name = os.path.splitext(os.path.basename(path))[0]
        self._overlay_name_var.set(name)
        artist = self._get_current_artist()
        self._overlay_artist_var.set(artist if artist else "")

    def _get_current_artist(self) -> str:
        """获取当前播放曲目的歌手名（优先扫描缓存，否则现场读标签）。"""
        if not self.audio_path:
            return ""
        if (self.current_song_index is not None
                and self.current_song_index < len(self.audio_items)):
            item = self.audio_items[self.current_song_index]
            if item.get("path") == self.audio_path:
                artist = item.get("artist")
                if artist:
                    return artist
        try:
            _, _, artist = self._get_metadata(self.audio_path)
            return artist
        except Exception:
            return ""

    @staticmethod
    def _build_lyric_stem(lines: list[tuple[float, str]]) -> list[int]:
        """提取主干歌词行（剔除逐字展开的中间态）。

        若某行去除空白后是下一行的前缀，则为逐字展开的中间态，跳过；
        返回保留行的原始索引列表。
        """
        def _norm(text: str) -> str:
            return text.replace("\u3000", "").replace(" ", "").strip()

        stem: list[int] = []
        for i, (_, text) in enumerate(lines):
            cur = _norm(text)
            if i + 1 < len(lines):
                nxt = _norm(lines[i + 1][1])
                if cur and nxt.startswith(cur) and nxt != cur:
                    continue
            stem.append(i)
        return stem

    def _update_lyric_overlay(self) -> None:
        """刷新浮层歌词行：中间为当前逐字行，上下为该行前后主干歌词。"""
        vars_ = self._overlay_lyric_vars
        if self._lyric_overlay is None or not vars_:
            return
        middle = len(vars_) // 2
        for var in vars_:
            var.set("")
        if not self.lrc_lines:
            vars_[middle].set("未加载歌词" if self.lrc_path is None
                              else "未找到时间轴歌词")
            self._set_overlay_translation("")
            self._refresh_overlay_time_hint()
            return

        # 当前行（-1 时按首行处理，与主窗口一致）
        cur = self.current_lrc_index if self.current_lrc_index >= 0 else 0
        stem_indices = self._build_lyric_stem(self.lrc_lines)

        # 定位中间行所属的主干分组
        g = bisect_right(stem_indices, cur) - 1
        if cur not in stem_indices:
            g += 1  # 逐字中间态属于下一个主干分组

        # 上下各 middle 行：主干完整歌词（去尾部占位空白）
        for offset in range(-middle, middle + 1):
            if offset == 0:
                continue
            idx = g + offset
            if 0 <= idx < len(stem_indices):
                text = self.lrc_lines[stem_indices[idx]][1].rstrip(" \u3000")
                vars_[middle + offset].set(text)

        # 中间行与现有解析一致（逐字原样）
        vars_[middle].set(self.lrc_lines[cur][1])
        # 翻译行（V1.12.0）：独立时间轴当前值（由 _sync_lyrics 统一维护，
        # 这里只回填缓存，避免浮层刷新反向改写翻译状态）
        self._set_overlay_translation(self._cur_trans_text,
                                      self._cur_trans_is_placeholder)
        # 悬停行的时间按钮随歌词滚动/跳转实时刷新（V1.12.1）
        self._refresh_overlay_time_hint()

    def _set_overlay_translation(self, text: str,
                                 placeholder: bool = False) -> None:
        """设置浮层翻译行（V1.11.0；V1.11.3 无翻译时隐藏该行）。

        只有**真实翻译**才显示：文本为空或为「下一句歌词」占位（placeholder）
        时 `pack_forget` 隐藏该行（不占空间，下方歌词行上移）；重新显示时按
        middle 行之后的位置插回，保持浮层行序。
        """
        var = getattr(self, "_overlay_trans_var", None)
        if var is not None:
            var.set(text if (text and not placeholder) else "")
        lbl = getattr(self, "_overlay_trans_label", None)
        if lbl is None:
            return
        show = bool(text.strip()) and not placeholder
        try:
            mapped = bool(lbl.winfo_manager())
        except tk.TclError:
            return
        if show and not mapped:
            rows = getattr(self, "_overlay_lyric_rows", [])
            anchor = rows[len(rows) // 2] if rows else None
            # 左侧缩进时间按钮宽 → 翻译与歌词文字左对齐（V1.12.5）
            pad = (8 + self._overlay_time_btn_width(), 8)
            if anchor is not None:
                lbl.pack(fill="x", padx=pad, pady=(0, 6), after=anchor)
            else:
                lbl.pack(fill="x", padx=pad, pady=(0, 6))
        elif not show and mapped:
            lbl.pack_forget()

    # ==================================================================
    # 桌面歌词条（独立置顶小窗：关闭 / 顶部 / 底部）
    # ==================================================================

    def _set_lyric_bar_mode(self, mode: str, persist: bool = True) -> None:
        """切换桌面歌词条模式（off / top / bottom / custom）。

        persist=False 供启动恢复与重置复用（不触发保存）。
        """
        if mode not in ("off", "top", "bottom", "custom"):
            mode = "off"
        self._lyric_bar_mode = mode
        if mode == "off":
            self._destroy_lyric_bar()
        else:
            self._ensure_lyric_bar()
            self._update_lyric_bar()
        self.op.refresh_lyric_mode_buttons()
        self._sync_lyric_custom_rows()
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_alpha(self, pct: float, persist: bool = True) -> None:
        """歌词条窗口透明度（30~100%，默认 85）。"""
        v = int(round(max(30.0, min(100.0, float(pct)))))
        self._lyric_bar_alpha = v
        if self._lyric_bar is not None:
            try:
                self._lyric_bar.attributes("-alpha", v / 100.0)
            except tk.TclError:
                pass
        self._sync_lyric_opt_display("alpha", v)
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_width(self, pct: float, persist: bool = True) -> None:
        """歌词条初始宽度（占屏幕 10~100%，默认 25）。

        拖动中实时改变条宽；X/Y 范围与数值由拖动完成后的
        `_finalize_lyric_bar_width` 统一更新（避免逐帧重算卡顿）。
        """
        v = int(round(max(10.0, min(100.0, float(pct)))))
        self._lyric_bar_width_pct = v
        self._update_lyric_bar(rebuild_text=False)
        self._sync_lyric_opt_display("width", v)
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_font_size(self, px: float, persist: bool = True) -> None:
        """歌词条字体大小（12~30 px，默认 18；随小屏缩放）。

        拖动中实时生效；不重算 X/Y 范围（按约定仅在锚点/宽度变化时计算），
        也不重排控件行（避免拖动中闪烁）。
        """
        v = int(round(max(12.0, min(30.0, float(px)))))
        self._lyric_bar_font_size = v
        try:
            self.lyric_bar_font.configure(size=self._font_size(v))
        except tk.TclError:
            pass
        self._update_lyric_bar(rebuild_text=False)
        self._sync_lyric_opt_display("font", v)
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_anchor(self, anchor: str, persist: bool = True) -> None:
        """设置自定义锚点（九宫格）：X/Y 重置为 0，并重算滑块范围。"""
        if anchor not in LYRIC_ANCHOR_FRAC:
            anchor = "c"
        self._lyric_bar_anchor = anchor
        self._lyric_bar_x = 0
        self._lyric_bar_y = 0
        self._refresh_lyric_xy_range()
        self._position_lyric_bar()
        self._sync_lyric_custom_rows()
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_x(self, px: float, persist: bool = True) -> None:
        """自定义模式 X 偏移（px，相对锚点）。

        按缓存范围钳制后轻量移动歌词条（不重建文本/不重排行）；
        范围仅在切换锚点或宽度调整完成时更新。
        """
        xmin, xmax, _, _ = self._lyric_bar_xy_ranges()
        v = int(round(max(float(xmin), min(float(xmax), float(px)))))
        self._lyric_bar_x = v
        self._position_lyric_bar()
        if persist:
            self._schedule_config_save()

    def _set_lyric_bar_y(self, px: float, persist: bool = True) -> None:
        """自定义模式 Y 偏移（px，相对锚点）。

        按缓存范围钳制后轻量移动歌词条（不重建文本/不重排行）；
        范围仅在切换锚点或宽度调整完成时更新。
        """
        _, _, ymin, ymax = self._lyric_bar_xy_ranges()
        v = int(round(max(float(ymin), min(float(ymax), float(px)))))
        self._lyric_bar_y = v
        self._position_lyric_bar()
        if persist:
            self._schedule_config_save()

    def _refresh_lyric_xy_range(self) -> None:
        """重算并缓存 X/Y 可调范围（仅切换锚点或宽度调整完成时调用）。

        条宽只按「默认宽度」（屏幕宽 × 宽度%）计算，不考虑歌词变长等
        实际加宽因素；按约定不做溢出补偿（极端情况下条可部分超出屏幕）。
        """
        fx, fy = LYRIC_ANCHOR_FRAC.get(self._lyric_bar_anchor, (0.5, 0.5))
        w = int(self.screen_w * self._lyric_bar_width_pct / 100)
        try:
            h = self.lyric_bar_font.metrics("linespace") + self._px(18)
        except Exception:
            h = self._px(40)
        xpad = max(0, self.screen_w - w)
        ypad = max(0, self.screen_h - h)
        self._lyric_xy_range = (
            int(round(-fx * xpad)), int(round((1.0 - fx) * xpad)),
            int(round(-fy * ypad)), int(round((1.0 - fy) * ypad)))

    def _lyric_bar_xy_ranges(self) -> tuple[int, int, int, int]:
        """X/Y 可调范围（缓存值；未计算过时惰性计算一次）。"""
        if self._lyric_xy_range is None:
            self._refresh_lyric_xy_range()
        return self._lyric_xy_range or (0, 0, 0, 0)

    def _finalize_lyric_bar_width(self) -> None:
        """宽度调整完成：重算 X/Y 范围、钳制并刷新滑块范围与数值。"""
        self._refresh_lyric_xy_range()
        xmin, xmax, ymin, ymax = self._lyric_bar_xy_ranges()
        cx = max(xmin, min(xmax, self._lyric_bar_x))
        cy = max(ymin, min(ymax, self._lyric_bar_y))
        if cx != self._lyric_bar_x or cy != self._lyric_bar_y:
            self._lyric_bar_x = cx
            self._lyric_bar_y = cy
            self._position_lyric_bar()
        op = getattr(self, "op", None)
        if op is not None:
            try:
                op.refresh_lyric_xy_ui()
            except Exception:
                pass

    def _sync_lyric_custom_rows(self) -> None:
        """刷新「歌词选项」区行显隐与锚点/XY 显示（面板未创建时忽略）。"""
        op = getattr(self, "op", None)
        if op is None:
            return
        try:
            op.sync_lyric_custom_rows()
        except Exception:
            pass

    def _sync_lyric_opt_display(self, which: str, v: int) -> None:
        """同步「歌词选项」滑块显示（面板未创建时忽略）。"""
        op = getattr(self, "op", None)
        if op is None:
            return
        fn = {"alpha": "set_lyric_alpha_display",
              "width": "set_lyric_width_display",
              "font": "set_lyric_font_display"}.get(which)
        if fn is None:
            return
        try:
            getattr(op, fn)(v)
        except Exception:
            pass

    def _ensure_lyric_bar(self) -> None:
        """创建桌面歌词条窗口：无修饰符 + 置顶 + 半透明 + 不占任务栏。"""
        if self._lyric_bar is not None:
            return
        bar = tk.Toplevel(self.root)
        bar.overrideredirect(True)   # 无窗口修饰符
        bar.configure(bg=BG_COLOR)
        for attr, val in (("-topmost", True),
                          ("-alpha", self._lyric_bar_alpha / 100.0),
                          ("-toolwindow", True)):
            try:
                bar.attributes(attr, val)
            except tk.TclError:
                pass
        self._lyric_bar_var = tk.StringVar(value="")
        self._lyric_bar_label = tk.Label(
            bar, textvariable=self._lyric_bar_var, bg=BG_COLOR,
            fg=ACCENT_COLOR, font=self.lyric_bar_font,
            anchor="center", justify="center")
        self._lyric_bar_label.pack(fill="both", expand=True)
        self._lyric_bar = bar
        # 点击穿透须在窗口映射后设置到顶层窗口（延迟一轮事件循环）
        try:
            bar.after(0,
                      lambda b=bar: self._enable_lyric_bar_click_through(b))
        except Exception:
            pass

    def _enable_lyric_bar_click_through(self, bar: tk.Toplevel) -> None:
        """Windows：为歌词条添加鼠标点击穿透（不遮挡下方窗口的点击操作）。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            import ctypes.wintypes as wintypes
            user32 = ctypes.windll.user32
            user32.GetParent.restype = wintypes.HWND
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetAncestor.restype = wintypes.HWND
            user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int,
                                              ctypes.c_long]
            inner = bar.winfo_id()
            hwnd = (user32.GetAncestor(inner, 2)      # GA_ROOT 顶层窗口
                    or user32.GetParent(inner) or inner)
            gwl_exstyle = -20
            style = user32.GetWindowLongW(hwnd, gwl_exstyle) & 0xFFFFFFFF
            user32.SetWindowLongW(
                hwnd, gwl_exstyle,
                style | 0x00000020    # WS_EX_TRANSPARENT 鼠标穿透
                | 0x00080000          # WS_EX_LAYERED（与 -alpha 配合）
                | 0x08000000)         # WS_EX_NOACTIVATE 点击不激活
        except Exception:
            pass

    def _destroy_lyric_bar(self) -> None:
        """销毁桌面歌词条窗口（幂等）。"""
        bar = self._lyric_bar
        self._lyric_bar = None
        self._lyric_bar_label = None
        if bar is not None:
            try:
                bar.destroy()
            except tk.TclError:
                pass

    def _current_stem_line_text(self) -> str:
        """当前播放位置对应的**完整主干行**文本（跳过逐字展开中间态）。"""
        if not self.lrc_lines:
            return ("未加载歌词" if self.lrc_path is None
                    else "未找到时间轴歌词")
        cur = self.current_lrc_index if self.current_lrc_index >= 0 else 0
        cur = max(0, min(cur, len(self.lrc_lines) - 1))
        stem = self._build_lyric_stem(self.lrc_lines)
        if not stem:
            return self.lrc_lines[cur][1].rstrip(" \u3000")
        g = bisect_right(stem, cur) - 1
        if cur not in stem:
            g += 1   # 逐字中间态属于下一个主干分组
        g = max(0, min(g, len(stem) - 1))
        return self.lrc_lines[stem[g]][1].rstrip(" \u3000")

    def _lyric_bar_xy_for(self, width: int, height: int) -> tuple[int, int]:
        """按当前模式/锚点/偏移计算条坐标（自定义模式不做屏内钳制）。"""
        xpad = self.screen_w - width
        ypad = self.screen_h - height
        if self._lyric_bar_mode == "custom":
            fx, fy = LYRIC_ANCHOR_FRAC.get(self._lyric_bar_anchor,
                                           (0.5, 0.5))
            return (int(round(xpad * fx)) + self._lyric_bar_x,
                    int(round(ypad * fy)) + self._lyric_bar_y)
        return xpad // 2, (0 if self._lyric_bar_mode == "top" else ypad)

    def _place_lyric_bar(self, width: int, height: int) -> None:
        """应用歌词条窗口尺寸与位置（兼容负坐标：超出屏幕时仍可定位）。"""
        x, y = self._lyric_bar_xy_for(width, height)
        try:
            self._lyric_bar.geometry(f"{width}x{height}{x:+d}{y:+d}")
            self._lyric_bar.lift()
        except tk.TclError:
            pass

    def _position_lyric_bar(self) -> None:
        """轻量移动歌词条（X/Y 拖动专用：不重建文本、不重新测量）。"""
        if self._lyric_bar is None:
            return
        width, height = self._lyric_bar_size
        if width <= 0 or height <= 0:
            self._update_lyric_bar()
            return
        self._place_lyric_bar(width, height)

    def _update_lyric_bar(self, rebuild_text: bool = True) -> None:
        """刷新歌词条内容与几何：宽度随歌词实时变化。

        初始宽度为屏幕的「默认宽度」比例（默认 25%）；歌词较长时加宽，
        上限为屏幕全宽。位置：顶部/底部模式贴屏幕上下边居中；自定义模式为
        锚点九宫格基础位置 + X/Y 偏移（锚点处为原点；按约定不做屏内钳制，
        极端情况下允许部分超出屏幕）。
        rebuild_text=False：宽度/字体拖动中复用缓存文本（免重建主干行）。
        """
        if self._lyric_bar is None or self._lyric_bar_var is None:
            return
        if rebuild_text or self._lyric_bar_text is None:
            self._lyric_bar_text = self._current_stem_line_text()
        text = self._lyric_bar_text or ""
        try:
            need = self.lyric_bar_font.measure(text) + self._px(40)
        except Exception:
            need = 0
        base = int(self.screen_w * self._lyric_bar_width_pct / 100)
        width = min(self.screen_w, max(base, need))
        height = self.lyric_bar_font.metrics("linespace") + self._px(18)
        self._lyric_bar_size = (width, height)
        # 先应用位置/尺寸，再写入歌词文本（V1.12.13）：
        # 先改文本会让窗口“先显示新歌词、后移动”，视觉上抖动一下
        self._place_lyric_bar(width, height)
        if rebuild_text or self._lyric_bar_var.get() != text:
            self._lyric_bar_var.set(text)

    # ==================================================================
    # 主循环
    # ==================================================================

    def _tick(self) -> None:
        """定时器回调：更新进度条、时间、歌词同步，检测曲目结束。"""
        if self.engine.ready and self.is_playing and not self.is_paused:
            # 累计播放时长（V1.12.0：仅实际播放计，暂停/停止不计）
            self._played_seconds += TICK_INTERVAL_MS / 1000.0
            if int(self._played_seconds) != self._footer_sec_snapshot:
                self._footer_sec_snapshot = int(self._played_seconds)
                self._refresh_footer_info()
            if not self.engine.is_busy():
                self._handle_track_end()
            elif not self.user_seeking:
                current = self._current_time()
                if self.duration:
                    self.seek_var.set(current)
                self._set_time_display(current)
                self._sync_lyrics(current)
        elif self.is_paused and not self.user_seeking:
            current = self._current_time()
            self._set_time_display(current)
        # 浮层底部进度块（浮层未打开时内部直接返回；V1.12.11）
        self._update_overlay_progress()
        self.root.after(TICK_INTERVAL_MS, self._tick)

    def _handle_track_end(self) -> None:
        """曲目播放结束后：优先播放插播列表队首，否则按模式导航。"""
        # ---- 插播优先（除「仅一首」模式外）----
        if self.play_mode != "single" and self.interlude_items:
            self._play_next_interlude()
            return

        if self.play_mode == "loop_one":
            if self.audio_path:
                self._seek_to(0.0)
                return
            self._reset_playback_state()
            return

        if self.play_mode == "single":
            self._reset_playback_state()
            return

        # ---- 全局模式：在全部已打开文件夹中继续（V1.12.0）----
        if self.global_mode:
            playlist = self._global_playlist()
            if playlist:
                cur = self._global_index_of(self.audio_path, playlist)
                if self.play_mode == "shuffle":
                    if cur is None:
                        next_g = random.randrange(len(playlist))
                    elif len(playlist) == 1:
                        next_g = 0
                    else:
                        choices = [i for i in range(len(playlist))
                                   if i != cur]
                        next_g = random.choice(choices)
                else:   # loop_all
                    next_g = 0 if cur is None else (cur + 1) % len(playlist)
                self._load_global_track(next_g, autoplay=True)
                return

        if not self.audio_items or self.current_song_index is None:
            self._reset_playback_state()
            return

        if self.play_mode == "shuffle":
            if len(self.audio_items) == 1:
                next_idx = self.current_song_index
            else:
                choices = [
                    i for i in range(len(self.audio_items))
                    if i != self.current_song_index
                ]
                next_idx = random.choice(choices)
            self._load_track_by_index(next_idx, autoplay=True)
            return

        # loop_all
        next_idx = (self.current_song_index + 1) % len(self.audio_items)
        self._load_track_by_index(next_idx, autoplay=True)

    def _play_next_interlude(self) -> None:
        """播放插播列表队首歌曲，并将其从列表中移除。"""
        if not self.interlude_items:
            return

        # 若处于移动模式，队首被消费需调整锁定索引
        if self._il_move_mode and self._move_locked_index is not None:
            if self._move_locked_index == 0:
                # 锁定项即队首，将被消费，退出移动模式
                self._il_move_confirm()
            else:
                # 队首移除后，所有后续索引前移一位
                self._move_locked_index -= 1

        item = self.interlude_items.pop(0)
        self._refresh_interlude_list()

        # 移动模式下恢复选中状态
        if self._il_move_mode and self._move_locked_index is not None:
            self.interlude_list.selection_set(self._move_locked_index)

        path = item.get("path")
        if not path or not os.path.exists(path):
            return
        # 同步 current_song_index 到此曲在主列表中的位置
        for i, main_item in enumerate(self.audio_items):
            if main_item.get("path") == path:
                self.current_song_index = i
                break
        # 加载并播放
        self.engine.load(path)
        self.audio_path = path
        self.duration = item.get("duration") or self.engine.get_duration(path)
        self._configure_seek_range()
        self._reset_playback_state()
        self._update_info()
        self._update_cover(path)
        lrc = item.get("lrc")
        if lrc and os.path.exists(lrc):
            self._load_lrc_file(lrc)
        else:
            self._apply_placeholder_lrc(path)
        self._play()

    # ==================================================================
    # 关闭
    # ==================================================================

    def on_close(self) -> None:
        """窗口关闭时的清理。"""
        if getattr(self, "_closing", False):
            return
        self._closing = True
        # V1.15.12：先放行所有 wait_variable 模态 —— 否则在主题界面/弹窗等模态
        # 打开时关窗，root.destroy() 后嵌套的 vwait 永不返回 → 进程挂在后台
        # （窗口没了、单实例 IPC 端口不释放 → 再也无法启动）
        try:
            utils.modal_wait_release_all()
        except Exception:
            pass
        self._flush_config_save()   # 兜底保存最新配置/文件夹
        self._stop_prefetch_poll()  # 停预下载轮询（V1.14.22）
        self._prefetch_gen += 1     # 让在途的预下载线程收尾退出
        worker = getattr(self, "_subtitle_worker", None)   # 回收转写子进程
        if worker is not None:
            try:
                worker.shutdown()
            except Exception:
                pass
        self._destroy_lyric_bar()   # 先销毁独立歌词条小窗
        self.engine.quit()
        self.root.destroy()
