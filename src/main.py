"""音乐播放器入口。

启动流程（V1.8.7 起；V1.9.0 lazy import 优化；V1.15.15 加 DPI 感知；
V1.15.17 移除启动画面）：
-1. 最开头【DPI 感知】：`_enable_dpi_awareness()`（Win8.1+ `shcore.SetProcessDpiAwareness(2)`，
    失败回退 `user32.SetProcessDPIAware()`）—— 必须在创建任何 Tk 窗口之前调用，让 Tk 按
    物理像素渲染，避免系统位图拉伸导致文字发虚 / 控件锯齿。
0. 最早期【单实例互斥】：直接尝试绑定 IPC 端口（轻量 ipc 模块，毫秒级，无重量级依赖）
   ——绑定成功即成为服务端，后续重复点击都会被识别并静默退出（消除多重启动窗口期）；
   绑定失败 = 已有实例 → 发送 SHOW/OPEN 通知后本进程直接退出（不创建任何窗口）。
1. 建隐藏根窗口（**V1.15.17 起不显示启动画面**：`splash.py` 文件保留但不再被使用）。
2. 构建主窗口：同步导入 UI 模块（cmd_analyze 等；重量级模块 numpy / sounddevice /
   soundfile / mutagen / PIL 在 audio_engine / cover_utils 中均为 PEP 810 lazy import，
   本阶段不加载）→ 由 run_app 显示主窗口、启动 IPC accept 循环（复用早前绑定的
   socket，窗口构建期间到达的通知由 listen backlog 缓存不丢失），并在主窗口显示后
   调度重量级模块的后台预热（cmd_analyze._preheat_heavy_modules）。
"""

import multiprocessing
import sys
import tkinter as tk

import ipc
import theme
import utils


def _enable_dpi_awareness() -> None:
    """DPI 感知（V1.15.15）：必须在创建任何 Tk 窗口之前调用。

    Win8.1+ 用 `shcore.SetProcessDpiAwareness(2)`（Per-Monitor DPI Aware，多显示器
    不同缩放也能正确处理）；旧系统 / 调用失败回退 `user32.SetProcessDPIAware()`。
    代码级声明在进程启动最早期执行，比打包清单 / 兼容性设置更可靠；
    非 Windows 直接返回。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
    except Exception:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_theme_from_config() -> str:
    """读取配置里的主题并应用（V1.15.3）。

    **必须在 `import app`（及 splash 等 UI 模块）之前调用**：各 UI 模块在导入时
    就通过 `from theme import BG_COLOR, ...` 把颜色捕获成自己的模块级常量。
    """
    try:
        import config_store
        config = config_store.load().get("config") or {}
        return theme.apply(config.get("theme") or theme.DEFAULT_THEME)
    except Exception:
        return theme.apply(theme.DEFAULT_THEME)


def main() -> None:
    # DPI 感知（V1.15.15）：必须最先执行（在任何 Tk 窗口创建之前）
    _enable_dpi_awareness()
    # 窗口版程序无控制台：第三方库（如 translators 经 exejs 调 node.exe）
    # 启动的控制台子进程会闪出黑窗 → 统一注入 CREATE_NO_WINDOW（V1.14.19）
    utils.suppress_child_console_windows()
    initial_file = sys.argv[1] if len(sys.argv) > 1 else None

    # 主题必须在导入 splash / app 之前应用（V1.15.3：颜色在模块导入时被捕获）
    _apply_theme_from_config()

    # 0. 最早期单实例互斥：绑定 IPC 端口（毫秒级；一旦成功，端口即被占用，
    #    此后用户如何快速重复点击都不会再出现多重启动）
    ipc_server = ipc.create_server()
    if ipc_server is None:
        # 端口已被占用 → 已有实例在运行：发送通知后本进程直接退出
        action = "OPEN" if initial_file else "SHOW"
        if ipc.notify_existing(action, initial_file or ""):
            if initial_file:
                print(f"已将文件发送至已运行的播放器: {initial_file}")
            else:
                print("已唤醒已运行的播放器。")
            return
        # 通知失败（端口被非常规占用）：继续启动（无 IPC 兜底，与旧行为一致）
        ipc_server = None

    # 1. 建隐藏根窗口（V1.15.17：启动画面已移除，不再创建 SplashWindow）
    root = tk.Tk()
    root.withdraw()
    # 内置字体（V1.13.1）：必须在创建任何 Font 之前加载，
    # 否则首帧会回退到系统字体（私有字体仅本进程可见，无需安装）
    utils.load_bundled_fonts()

    # 2. 构建主窗口并显示（同步导入：UI 模块轻量，重量级模块一律 lazy）→
    #    run_app 启动 IPC accept 循环并进入事件循环
    from cmd_analyze import run_app
    run_app(root, initial_file, ipc_server=ipc_server)


if __name__ == "__main__":
    # PyInstaller 打包后 multiprocessing（spawn）启的子进程是同一个 exe：
    # freeze_support() 必须最先调用，由其截获 `--multiprocessing-fork` 并进入
    # 语音转写 worker 主循环，而不是又开一个播放器（V1.14.7）
    multiprocessing.freeze_support()
    main()