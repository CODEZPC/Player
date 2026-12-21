"""共享工具函数 —— 无外部业务依赖的纯工具。"""

import os
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from typing import TYPE_CHECKING

if TYPE_CHECKING:   # 仅类型检查：app 依赖 utils，运行时导入会循环
    from app import LrcPlayerApp


# ===========================================================================
# 应用元信息（版本号唯一出处：改版本号只需改这里）
# ===========================================================================

APP_NAME = "Player PRO"
APP_VERSION = "1.15.14"


# ===========================================================================
# 系统资源
# ===========================================================================

def next_forward_index(pending, times, position: float) -> int:
    """从当前播放位置起环找「下一个仍待处理」的下标（V1.14.14）。

    用途：转写分段与歌词翻译在用户拖动进度条后**实时跟随新位置**——
    先处理位置所在的那一项，然后依次向后，到末尾再回到开头。

    Args:
        pending: 仍待处理的下标集合（须为 `times` 的合法下标）。
        times: 全部项的起始时间（升序）。
        position: 当前播放位置（秒）。
    """
    if not pending:
        raise ValueError("pending 不能为空")
    n = len(times)
    cur = 0
    for i, ts in enumerate(times):
        if ts <= position:
            cur = i
        else:
            break
    for k in range(n):
        i = (cur + k) % n
        if i in pending:
            return i
    return next(iter(pending))


def available_physical_memory() -> int:
    """当前可用物理内存（字节；V1.14.10）。

    用 Windows `GlobalMemoryStatusEx` 的 `ullAvailPhys`（任务管理器「可用」）。
    取不到时返回 -1（调用方应视为「未知」而非「不足」，避免误拦）。
    注：V1.14.18 起转写前的内存门槛已取消，本函数暂无调用方，保留备用。
    """
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return -1
        return int(status.ullAvailPhys)
    except Exception:
        return -1


def suppress_child_console_windows(force: bool = False) -> None:
    """禁止第三方库启动的**控制台子进程**弹出黑窗（V1.14.19，仅 Windows）。

    背景：`translators` 的 Bing 引擎通过 `exejs` 调 `node.exe` 计算 token
    （`server.get_tk` → `exejs.evaluate`），每次会 `subprocess.run` 一个
    `node.exe`。打包成窗口程序（`--windowed`）后，控制台子进程会**闪出一个
    黑色终端窗口**；并行翻译时同时出现多个，表现为「大量终端窗口一闪而过」。

    做法：给 `subprocess.Popen.__init__` 统一注入 `CREATE_NO_WINDOW`
    （`0x08000000`）。只在**自身没有控制台**（窗口版 / `pythonw`）时启用，
    控制台开发环境保持原样；`force=True` 供「已把 stdout 换成哑对象」的
    转写子进程显式启用。一次覆盖所有第三方库，无需改动它们。
    """
    if os.name != "nt":
        return
    if not force and sys.stdout is not None and sys.stderr is not None:
        return                      # 有控制台（源码/控制台版），保持原行为
    try:
        import subprocess

        orig_init = subprocess.Popen.__init__
        if getattr(orig_init, "_no_window_patched", False):
            return
        create_no_window = 0x08000000   # CREATE_NO_WINDOW

        def patched(self, *args, **kwargs):
            try:
                flags = int(kwargs.get("creationflags") or 0)
                kwargs["creationflags"] = flags | create_no_window
            except Exception:
                pass
            return orig_init(self, *args, **kwargs)

        patched._no_window_patched = True           # type: ignore[attr-defined]
        subprocess.Popen.__init__ = patched         # type: ignore[method-assign]
    except Exception:
        pass


# ===========================================================================
# 时间格式化
# ===========================================================================

def format_time(seconds: float | None) -> str:
    """将秒数格式化为 mm:ss 字符串。"""
    if seconds is None:
        return "--:--"
    total = int(max(0.0, seconds))
    minutes = total // 60
    secs = total % 60
    return f"{minutes:02d}:{secs:02d}"


def format_hms(seconds: float) -> str:
    """将秒数格式化为 hh:mm:ss 字符串。"""
    total = int(max(0.0, seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


# ===========================================================================
# 文本文件读取
# ===========================================================================

def read_text_file(path: str) -> str | None:
    """尝试多种编码读取文本文件内容。

    utf-8-sig 优先：对带 BOM 的 UTF-8 文件自动剥离开头的 BOM 字符
    （BOM 混入歌词文本会干扰行首时间标签解析与逐字展开，V1.8.5）。
    """
    encodings = ["utf-8-sig", "utf-8", "gbk", "gb18030"]
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeError:
            continue
        except OSError:
            return None
    return None


# ===========================================================================
# 音频时长（线程安全）
# ===========================================================================

def get_duration_mutagen(path: str) -> float | None:
    """用 mutagen 读取音频时长（线程安全，不占用音频设备）。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".mp3":
            from mutagen.mp3 import MP3
            return MP3(path).info.length
        elif ext == ".flac":
            from mutagen.flac import FLAC
            return FLAC(path).info.length
        elif ext == ".ogg":
            from mutagen.oggvorbis import OggVorbis
            return OggVorbis(path).info.length
        elif ext == ".wav":
            from mutagen.wave import WAVE
            return WAVE(path).info.length
    except Exception:
        pass
    return None


# ===========================================================================
# 进度条
# ===========================================================================

# 1/8 ~ 8/8 方块（U+258F…U+2588）：进度条按 1/8 格精度填充（V1.14.22）
BAR_EIGHTHS = "▏▎▍▌▋▊▉█"
BAR_FULL = BAR_EIGHTHS[-1]
BAR_EMPTY = "\u3000"        # 全角空格：与 1 个 █ 等宽，保证各进度对齐（V1.14.22）


def make_progress_bar(pct: float, width: int = 10) -> str:
    """生成文字进度条：`███▌　　　　 45%`（1/8 方块精度）。

    Args:
        pct: 百分比 0~100（越界自动钳制）。
        width: 总格数（每格再细分为 8 份，即 width×8 级精度）。

    空白格用**全角空格**（U+3000）补齐——`█` 是整字宽，用半角空格补会让
    「不满的进度」比满格进度短，后面的百分比数字左右乱跳；一个 `█` 对应
    一个全角空格才对得齐。同一 width 下各进度文本等宽。
    """
    try:
        value = float(pct)
    except Exception:
        value = 0.0
    value = max(0.0, min(100.0, value))
    cells = max(1, int(width))
    steps = int(round(value / 100.0 * cells * 8))
    steps = max(0, min(cells * 8, steps))
    full, rest = divmod(steps, 8)
    bar = BAR_FULL * full
    if rest and full < cells:
        bar += BAR_EIGHTHS[rest - 1]
    bar = bar.ljust(cells, BAR_EMPTY)
    return f"{bar} {value:.0f}%"


# ===========================================================================
# 状态栏分隔线
# ===========================================================================

def status_sep(parent: tk.Frame, fg_color: str = "#C8C8C8") -> None:
    """状态栏分隔竖线。"""
    sep = tk.Frame(parent, bg=fg_color, width=1, height=18)
    sep.pack(side="left", pady=3)


# ===========================================================================
# 悬停提示
# ===========================================================================

def bind_tooltip(widget: tk.Widget, text_var: tk.StringVar,
                 app: "LrcPlayerApp", font: tkfont.Font) -> None:
    """给状态栏标签绑定悬停提示。

    Args:
        app: LrcPlayerApp 实例，需具有 _tooltip 属性（类型仅作注解，
            见文件顶部 `TYPE_CHECKING` 导入）。
    """
    def _enter(event: tk.Event) -> None:
        if app._tooltip:
            return
        t = tk.Toplevel(widget)
        t.wm_overrideredirect(True)
        x = event.x_root + 10
        y = event.y_root - 10
        t.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(t, text=text_var.get(), bg="#FFFFCC", fg="black",
                       font=font, padx=4, pady=2)
        lbl.pack()
        app._tooltip = t

    def _leave(_event: tk.Event) -> None:
        if app._tooltip:
            app._tooltip.destroy()
            app._tooltip = None

    widget.bind("<Enter>", _enter)
    widget.bind("<Leave>", _leave)


# ===========================================================================
# 资源路径（开发 / Nuitka / PyInstaller 兼容）
# ===========================================================================

def _nuitka_exe_dir() -> str | None:
    """Nuitka 编译环境：返回 exe 所在目录；未编译（开发）返回 None。

    注意：Nuitka 下不能用于定位 exe 的特征——
    `sys.executable` 指向内部的 python.exe、`__file__` 为虚拟路径；
    只有 `sys.argv[0]`（启动时规范化）指向真实 exe（V1.8.6 实测验证）。
    """
    if "__compiled__" not in globals():
        return None
    return os.path.dirname(os.path.abspath(sys.argv[0]))


def resource_path(relative_path: str) -> str:
    """获取资源的绝对路径，兼容开发环境与打包环境（Nuitka / PyInstaller）。

    - 开发环境：从本文件（`src/`）向上找 `_internal`（V1.15.0 源码迁入 src/）；
    - Nuitka 打包（dist/main：exe 旁 `_internal`）：`sys.argv[0]` 目录的 `_internal`；
    - PyInstaller（旧）：`sys._MEIPASS`（--add-data 已把 _internal 内容放入其根）。
    """
    meipass = getattr(sys, "_MEIPASS", None)   # PyInstaller（保留向后兼容）
    if meipass:
        base_path = meipass
    else:
        exe_dir = _nuitka_exe_dir()            # Nuitka：exe 旁 _internal
        if exe_dir is not None:
            base_path = os.path.join(exe_dir, "_internal")
        else:                                  # 开发环境：向上找 _internal
            base_path = _internal_dir_from(
                os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def _internal_dir_from(start_dir: str) -> str:
    """从 `start_dir` 向上最多 4 层找 `_internal`（V1.15.0）。

    源码在 `src/`、数据目录在项目根时，直接用 `脚本目录/_internal` 会找不到。
    """
    cur = os.path.abspath(start_dir)
    for _ in range(4):
        candidate = os.path.join(cur, "_internal")
        if os.path.isdir(candidate):
            return candidate
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.join(os.path.abspath(start_dir), "_internal")


# ===========================================================================
# 内置字体（V1.13.1：随程序打包，未安装系统字体也能用）
# ===========================================================================

BUNDLED_FONT_REL = "fonts/JC-600W.ttf"   # 相对 `_internal` 的路径（ASCII 文件名：避免打包脚本中文路径乱码）
FONT_LOAD_WARNING = ""      # 加载失败时的提示文本（空 = 正常）
_fonts_loaded = False       # 幂等标记


def load_bundled_fonts() -> tuple[bool, str]:
    """加载随程序打包的字体（Windows `AddFontResourceExW` 私有字体，无需安装）。

    幂等：重复调用只生效一次。返回 `(是否成功, 失败原因)`；失败原因同时
    写入模块级 `FONT_LOAD_WARNING`，供主窗口建成后弹窗提示。
    非 Windows 平台直接跳过（不算失败）。
    """
    global _fonts_loaded, FONT_LOAD_WARNING
    if _fonts_loaded:
        return (FONT_LOAD_WARNING == ""), FONT_LOAD_WARNING
    _fonts_loaded = True
    if os.name != "nt":
        FONT_LOAD_WARNING = ""
        return True, ""
    path = resource_path(BUNDLED_FONT_REL)
    if not os.path.isfile(path):
        FONT_LOAD_WARNING = (f"内置字体文件缺失：\n{path}\n\n"
                             "界面将使用系统默认字体。")
        return False, FONT_LOAD_WARNING
    try:
        import ctypes
        FR_PRIVATE = 0x10        # 仅本进程可用，不写注册表
        added = ctypes.windll.gdi32.AddFontResourceExW(path, FR_PRIVATE, 0)
    except Exception as exc:     # noqa: BLE001
        FONT_LOAD_WARNING = (f"内置字体加载失败：{exc}\n\n"
                             "界面将使用系统默认字体。")
        return False, FONT_LOAD_WARNING
    if not added:
        FONT_LOAD_WARNING = ("内置字体加载失败（系统未接受该字体文件）：\n"
                             f"{path}\n\n界面将使用系统默认字体。")
        return False, FONT_LOAD_WARNING
    FONT_LOAD_WARNING = ""
    return True, ""


# ===========================================================================
# 模态等待登记（V1.15.12）
# ===========================================================================
# 全窗口模态（show_dialog / FileSelector / ThemePicker 及其嵌套面板）都用
# `root.wait_variable(完成变量)` 阻塞等待 —— Tcl 里会开一层嵌套 vwait。
# **在模态打开时关闭窗口**：`root.destroy()` 后那层 vwait 永远不会返回 →
# Python 进程挂在后台（窗口没了、单实例 IPC 端口不释放 → 再也起不来）。
# 因此所有 wait 先把完成变量登记到这里；`app.on_close()` 在 destroy **之前**
# 调 `modal_wait_release_all()` 把它们 set(True) → 嵌套 vwait 返回、调用栈
# 正常展开（各模态自己的 finally 会清理并吞掉 TclError）。

_MODAL_WAIT_VARS: list = []


def modal_wait_begin(var) -> None:
    """登记一个正在 `wait_variable` 的完成变量（V1.15.12）。"""
    if var not in _MODAL_WAIT_VARS:
        _MODAL_WAIT_VARS.append(var)


def modal_wait_end(var) -> None:
    """注销完成变量（wait 返回后调用，V1.15.12）。"""
    try:
        _MODAL_WAIT_VARS.remove(var)
    except ValueError:
        pass


def modal_wait_release_all() -> None:
    """放行所有在等的模态（应用关闭时调用，V1.15.12；容错已销毁的解释器）。"""
    for var in list(_MODAL_WAIT_VARS):
        try:
            var.set(True)
        except Exception:
            pass


# ===========================================================================
# 全窗口 Frame 滑入 / 滑出动画（V1.15.7）
# ===========================================================================
#
# 用于所有「全窗口 Frame 界面」（打开文件 / 主题选择 / 重命名面板 / 歌词浮层 /
# 全屏封面）：打开时由窗口下边缘向上滑入并**减速**（ease-out），退出反之——
# 向下**加速**滑出（ease-in）；滑动同时把子树控件的颜色由「面板底色」插值到
# 本色（渐显），退出时插值回底色（渐隐）。
#
# Tk 子控件没有透明度选项，所以「渐显/渐隐」用**颜色线性插值**实现（控件从与
# 底色同色 → 本色）；ttk 控件（滚动条 / 下拉）与图片没有逐控件颜色，不变。

_ANIM_IN_MS = 220       # 进场时长
_ANIM_OUT_MS = 180      # 退场时长
_ANIM_STEP_MS = 12      # 帧间隔
_ANIM_FADE_START = 2.0 / 3.0   # 滑到该进度后才开始渐显（最后 1/3 渐显完；退场对称）

# 参与颜色渐变的控件选项（控件存在该选项才处理）
_ANIM_COLOR_OPTIONS = (
    "background", "foreground",
    "activebackground", "activeforeground",
    "selectbackground", "selectforeground",
    "insertbackground",
)

_anim_token = [0]                      # 全局动画序号（取消旧动画用）
_anim_owners: dict[int, int] = {}      # id(frame) → 当前生效的动画序号

# ---- 动画档位（V1.15.8）----
# full = 全开；compat = 兼容（只关全窗口 Frame 滑动）；off = 关闭（含操作列表平滑 + 弹窗动画）
ANIM_FULL = "full"
ANIM_COMPAT = "compat"
ANIM_OFF = "off"
ANIM_MODES = (ANIM_FULL, ANIM_COMPAT, ANIM_OFF)
ANIM_LABELS = {ANIM_FULL: "全开", ANIM_COMPAT: "兼容", ANIM_OFF: "关闭"}

_anim_window_on = True     # 全窗口 Frame 滑入/滑出
_anim_smooth_on = True     # 操作列表平滑滚动（SmoothScrollFrame）
_anim_dialog_on = True     # 全窗口弹窗动画（show_dialog 点→线→面）


def set_anim_mode(mode: object) -> str:
    """设置动画档位，返回规范值（V1.15.8）。

    - `full`（全开）：三类动画全开
    - `compat`（兼容）：关全窗口 Frame 滑动（保留操作列表平滑 + 弹窗动画）
    - `off`（关闭）：三类全关（操作列表平滑 + 弹窗动画 + 全窗口滑动）
    """
    global _anim_window_on, _anim_smooth_on, _anim_dialog_on
    m = str(mode) if mode in ANIM_MODES else ANIM_FULL
    _anim_window_on = (m == ANIM_FULL)
    _anim_smooth_on = (m != ANIM_OFF)
    _anim_dialog_on = (m != ANIM_OFF)
    return m


def anim_window_enabled() -> bool:
    """全窗口 Frame 滑入/滑出动画是否开启。"""
    return _anim_window_on


def anim_smooth_enabled() -> bool:
    """操作列表平滑滚动是否开启。"""
    return _anim_smooth_on


def anim_dialog_enabled() -> bool:
    """全窗口弹窗动画是否开启。"""
    return _anim_dialog_on


def _fade_progress(t_lin: float, rising: bool) -> float:
    """渐显/渐隐进度：只占**最后 1/3** 时长（退场对称：前 1/3 内渐隐完，之后纯滑动）。"""
    if rising:
        p = (t_lin - _ANIM_FADE_START) / (1.0 - _ANIM_FADE_START)
    else:
        p = 1.0 - t_lin / (1.0 - _ANIM_FADE_START)
    return 0.0 if p < 0.0 else (1.0 if p > 1.0 else p)


def _parse_hex_color(value: object) -> tuple[int, int, int] | None:
    """`#RRGGBB` / `#RGB` → `(r, g, b)`；解析不了（命名色等）返回 None。"""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if len(s) == 7 and s[0] == "#":
        try:
            return int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
        except ValueError:
            return None
    if len(s) == 4 and s[0] == "#":
        try:
            return (int(s[1] * 2, 16), int(s[2] * 2, 16), int(s[3] * 2, 16))
        except ValueError:
            return None
    return None


def _mix_hex(a: tuple[int, int, int], b: tuple[int, int, int],
            t: float) -> str:
    """颜色线性插值：t=0 → a，t=1 → b。"""
    return "#%02X%02X%02X" % (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def _collect_fade_specs(frame: tk.Misc, base: tuple[int, int, int]):
    """收集 `frame` 子树里可做颜色渐变的控件。

    返回 `[(widget, [(option, 目标色字符串, 目标 RGB), ...]), ...]`；
    只记录「目标色 != 面板底色」的选项（等于底色的渐变没意义）。
    ttk 控件没有逐控件颜色（`keys()` 里没有这些选项）→ 自动跳过。
    """
    specs = []
    stack: list = [frame]
    while stack:
        w = stack.pop()
        try:
            stack.extend(w.winfo_children())
        except tk.TclError:
            continue
        try:
            keys = set(w.keys())
        except tk.TclError:
            continue
        items = []
        for opt in _ANIM_COLOR_OPTIONS:
            if opt not in keys:
                continue
            try:
                raw = w.cget(opt)
            except tk.TclError:
                continue
            rgb = _parse_hex_color(raw)
            if rgb is None or rgb == base:
                continue
            items.append((opt, str(raw), rgb))
        if items:
            specs.append((w, items))
    return specs


def _overlay_height(root: tk.Misc, frame: tk.Misc) -> int:
    """窗口高度（拿不到就用请求高 / 屏幕高兑底）。"""
    try:
        h = int(root.winfo_height())
        if h > 1:
            return h
        h = int(root.winfo_reqheight())
        if h > 1:
            return h
    except (tk.TclError, ValueError):
        pass
    try:
        h = int(frame.winfo_screenheight())
        if h > 1:
            return h
    except (tk.TclError, ValueError):
        pass
    return 600


def _run_overlay_anim(root: tk.Misc, frame: tk.Misc, ms: int, rising: bool,
                      on_done=None) -> None:
    """驱动一次滑入/滑出动画（不阻塞，靠 `root.after`）。

    - `rising=True`（进场）：y 从 h → 0，缓动 ease-out（减速），颜色 底色 → 本色
    - `rising=False`（退场）：y 从 0 → h，缓动 ease-in（加速），颜色 本色 → 底色
    结束时若传了 `on_done` 则调用它（通常做 destroy / 结束模态）。
    同一 frame 上重复启动时，旧动画自动作废。
    """
    try:
        base = _parse_hex_color(frame.cget("background")) or (0, 0, 0)
    except tk.TclError:
        base = (0, 0, 0)
    specs = _collect_fade_specs(frame, base)
    h = _overlay_height(root, frame)

    _anim_token[0] += 1
    token = _anim_token[0]
    key = id(frame)
    _anim_owners[key] = token

    def alive() -> bool:
        return _anim_owners.get(key) == token

    def apply(t_lin: float) -> None:
        if rising:
            e = 1.0 - (1.0 - t_lin) ** 3          # ease-out：减速
            y = int(round(h * (1.0 - e)))
        else:
            e = t_lin * t_lin                     # ease-in：加速
            y = int(round(h * e))
        fade = _fade_progress(t_lin, rising)
        try:
            frame.place_configure(y=y)
        except tk.TclError:
            return
        if last_fade[0] == fade:
            return
        last_fade[0] = fade
        for w, items in specs:
            for opt, to_str, to_rgb in items:
                val = to_str if fade >= 0.999 else _mix_hex(base, to_rgb, fade)
                try:
                    w.configure(**{opt: val})
                except tk.TclError:
                    pass

    last_fade: list = [None]

    clock = {"t0": time.monotonic()}

    def finish() -> None:
        _anim_owners.pop(key, None)
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass

    def step() -> None:
        if not alive():
            return
        try:
            t = min(1.0, (time.monotonic() - clock["t0"]) * 1000.0
                    / max(1, ms))
            apply(t)
            # 强制同步重绘：Tk 默认把重绘拖到 idle，逐帧位移动画若不等重绘完成，
            # 旧位置会留在屏幕上→「残影/重影」（V1.15.8 修）
            root.update_idletasks()
        except tk.TclError:
            finish()
            return
        if t < 1.0:
            try:
                root.after(_ANIM_STEP_MS, step)
            except tk.TclError:
                finish()
        else:
            finish()

    apply(0.0)
    try:
        root.update_idletasks()
    except tk.TclError:
        pass
    clock["t0"] = time.monotonic()      # 计时从首帧布置完成之后开始
    try:
        root.after(_ANIM_STEP_MS, step)
    except tk.TclError:
        finish()


def slide_in(root: tk.Misc, frame: tk.Misc, ms: int = _ANIM_IN_MS) -> None:
    """全窗口 Frame 从窗口下边缘向上滑入（减速）+ 子控件颜色渐显（V1.15.7）。

    调用后立即返回；动画由 `root.after` 驱动（`wait_variable` 模态 / mainloop 均可）。
    `动画`档位非「全开」时直接到终态（不播动画，V1.15.8）。
    """
    if not _anim_window_on:
        try:
            frame.place_configure(y=0)
        except tk.TclError:
            pass
        return
    _run_overlay_anim(root, frame, ms, True, None)


def slide_out(root: tk.Misc, frame: tk.Misc, ms: int = _ANIM_OUT_MS,
              on_done=None) -> None:
    """全窗口 Frame 向下加速滑出 + 渐隐；结束后调 `on_done()`（V1.15.7）。

    幂等：同一 frame 重复调用只有最后一次生效（旧动画自动作废）。
    `动画`档位非「全开」时直接调 `on_done`（立即销毁，V1.15.8）。
    """
    if not _anim_window_on:
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass
        return
    _run_overlay_anim(root, frame, ms, False, on_done)

