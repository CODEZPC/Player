"""启动画面窗口 —— 在主窗口构建前显示，掩盖重量级模块导入耗时（类似 PS/Unity）。

特性：
- 无窗口修饰符（无边框、无标题栏，`overrideredirect`）
- 屏幕居中
- 主题与主程序匹配（深色背景 + 强调色）
- 内容：应用图标 + 应用名 + 版本号 + 加载动画（不定进度条）

注意：本模块刻意保持轻量（只依赖 tkinter / utils；PIL 在启动画面构建时经
函数内导入按需加载，`import splash` 本身不加载 PIL，V1.9.1），
**不要** import app / audio_engine 等重量级模块，否则启动画面会延迟出现。
"""

import tkinter as tk
from tkinter import ttk, font as tkfont

import theme
from theme import ACCENT_COLOR, BG_COLOR, FG_COLOR, SUBTLE_COLOR
from theme import TRANSLATION_COLOR
from utils import APP_NAME, resource_path


# ---- 主题常量（V1.15.3：统一取自 theme.py，不再单独硬编码） ----
SPLASH_BG = BG_COLOR
SPLASH_FG = FG_COLOR
SPLASH_ACCENT = ACCENT_COLOR
SPLASH_SUBTLE = SUBTLE_COLOR
SPLASH_MUTED = TRANSLATION_COLOR


class SplashWindow(tk.Toplevel):
    """无边框、居中、主题匹配的启动画面。"""

    WIDTH = 420
    HEIGHT = 280

    def __init__(self, root: tk.Tk, version: str, app_name: str = APP_NAME) -> None:
        super().__init__(root)
        self.overrideredirect(True)          # 无窗口修饰符（无边框/标题栏/关闭钮）
        self.configure(bg=SPLASH_BG)

        # 屏幕居中
        x = (self.winfo_screenwidth() - self.WIDTH) // 2
        y = (self.winfo_screenheight() - self.HEIGHT) // 2
        self.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")

        self._build(app_name, version)
        self.lift()
        self.focus_force()

    # ---------------------------------------------------------------
    # 构建
    # ---------------------------------------------------------------

    def _build(self, app_name: str, version: str) -> None:
        """构建启动画面内容：图标 / 应用名 / 版本号 / 进度条 / 状态文字。"""
        # 图标：构建时同步加载并显示（V1.9.1；PIL 仍经函数内导入，
        # `import splash` 本身不加载 PIL）；失败退文字 ♪。
        self._icon_photo = None
        photo = self._load_icon()
        if photo is not None:
            self._icon_photo = photo        # 防止被 GC
            tk.Label(self, image=photo, bg=SPLASH_BG).pack(pady=(36, 10))
        else:
            tk.Label(self, text="♪",
                     font=tkfont.Font(family="江城圆体 600W", size=42),
                     fg=SPLASH_ACCENT, bg=SPLASH_BG).pack(pady=(30, 0))

        # 应用名
        tk.Label(self, text=app_name,
                 font=tkfont.Font(family="江城圆体 600W", size=24, weight="bold"),
                 fg=SPLASH_FG, bg=SPLASH_BG).pack()

        # 版本号
        tk.Label(self, text=f"V{version}\n请稍后……",
                 font=tkfont.Font(family="江城圆体 600W", size=14),
                 fg=SPLASH_ACCENT, bg=SPLASH_BG).pack(pady=(2, 20))

        # 加载进度条（不定模式，滚动动画）
        style = ttk.Style(self)
        # Windows 默认 ttk 主题为 vista，原生渲染会忽略 background/troughcolor 等
        # 自定义选项（表现为白底绿块）。强制切到 clam（与主程序一致）样式才生效。
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Splash.Horizontal.TProgressbar",
                        troughcolor=SPLASH_SUBTLE,
                        background=SPLASH_ACCENT,
                        bordercolor=SPLASH_BG,
                        lightcolor=SPLASH_ACCENT,
                        darkcolor=SPLASH_ACCENT)
        self._bar = ttk.Progressbar(self, style="Splash.Horizontal.TProgressbar",
                                    mode="indeterminate", length=300)
        self._bar.pack(pady=(0, 14))
        self._bar.start(25)

    def _load_icon(self) -> "ImageTk.PhotoImage | None":
        """构建时同步加载 MP.ico 并缩放到 72x72；失败返回 None（退文字 ♪）。

        PIL 经函数内导入：`import splash` 不加载 PIL，但图标在启动画面构建时
        同步完成、正常显示（V1.9.1 由「♬ 占位 + 异步替换」方案改回）。
        """
        try:
            from PIL import Image, ImageTk
            img = Image.open(resource_path("MP.ico"))
            img = img.resize((72, 72), Image.LANCZOS)
            return ImageTk.PhotoImage(img)
        except Exception:
            return None

    # ---------------------------------------------------------------
    # 对外接口
    # ---------------------------------------------------------------

    def close(self) -> None:
        """停止动画并销毁启动画面（幂等，容错已销毁的 Tcl 对象）。"""
        try:
            # 先停止进度条动画，避免应用/窗口销毁时残留 after 回调报 Tcl 错误
            if self._bar is not None:
                try:
                    self._bar.stop()
                except tk.TclError:
                    pass
            if self.winfo_exists():
                self.destroy()
        except tk.TclError:
            pass
