"""配置持久化 —— 读写 `_internal/config/data.json`。

结构：
{
  "folders": [path, ...],      # 已加载的文件夹（下次启动自动恢复，不存在则跳过）
  "active_folder": path|null,  # 上次选中的文件夹
  "default_playlist": [path, ...],  # 「默认播放列表」（打开的单曲，V1.15.2；不自动剔除失效文件）
  "config": {                  # 右侧操作栏 / 播放模式 / 置顶 / 桌面歌词条 配置
    "speed", "pitch_fix", "pitch_shift", "volume",
    "lrc_offset", "balance", "gain", "play_mode", "always_on_top",
    "lyric_bar", "lyric_alpha", "lyric_width", "lyric_font",
    "lyric_anchor", "lyric_x", "lyric_y"
  }
}

读写均容错：损坏/缺失时返回默认结构；写前自动创建目录。
"""

import json
import os
import sys

DEFAULTS: dict = {
    "folders": [],
    "active_folder": None,
    "default_playlist": [],   # 默认播放列表（V1.15.2：打开的单曲文件路径）
    "config": {
        "speed": 1.0,
        "pitch_fix": False,
        "pitch_shift": 0.0,
        "volume": 100.0,
        "lrc_offset": 0.0,
        "balance": 0.0,
        "gain": 1.0,
        "play_mode": "loop_all",
        "global_mode": False,   # 全局模式：列表/随机在全部已打开文件夹中执行（V1.12.0）
        "always_on_top": False,
        "lyric_bar": "off",       # 桌面歌词条：off / top / bottom / custom
        "lyric_anchor": "c",     # 自定义锚点（九宫格：tl/t/tr/l/c/r/bl/b/br）
        "lyric_x": 0,            # 自定义 X 偏移（px，相对锚点）
        "lyric_y": 0,            # 自定义 Y 偏移（px，相对锚点）
        "lyric_alpha": 85,       # 歌词条透明度（30~100 %）
        "lyric_width": 25,       # 歌词条初始宽度（占屏幕 %）
        "lyric_font": 18,        # 歌词条字体大小（px）
        "play_seconds": 0,       # 累计播放秒数（V1.12.0：操作栏底部「已陪伴你 X 小时」）
        "experimental": False,   # 实验性功能（V1.14.0）
        "auto_translate": False,  # 歌词自动翻译（V1.14.0）
        "translate_engine": "bing",  # 翻译引擎：bing / bilibili（V1.14.0）
        "auto_subtitle": False,  # 自动字幕（V1.14.0；V1.14.3 接入转写）
        "translate_parallel": 7,  # 翻译并行度 1~10（V1.14.3）
        "theme": "dark",        # 主题（V1.15.3；重启后生效）
        "anim_mode": "full",    # 动画档位（V1.15.8：full 全开 / compat 兼容 / off 关闭）
        "btn_skin": True,       # 按钮皮肤开关（V1.15.15：立即生效；默认开）
    },
}


def _base_dir() -> str:
    """配置根目录（`_internal`）。

    - 开发环境：从本文件（`src/`）向上找 `_internal`（V1.15.0 源码迁入 src/）；
    - Nuitka 打包（dist/main）：exe 旁 _internal（sys.argv[0] 目录；V1.8.6；
      与 utils.resource_path 保持同一策略）；
    - PyInstaller（旧）：sys._MEIPASS（--add-data 已把 _internal 内容放入其根）。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    if "__compiled__" in globals():     # Nuitka：exe 旁 _internal
        return os.path.join(
            os.path.dirname(os.path.abspath(sys.argv[0])), "_internal")
    return utils_like_internal_dir(os.path.dirname(os.path.abspath(__file__)))


def utils_like_internal_dir(start_dir: str) -> str:
    """从 `start_dir` 向上最多 4 层找 `_internal`，找不到时退回 `start_dir/_internal`。"""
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


def data_path() -> str:
    """data.json 绝对路径。"""
    return os.path.join(_base_dir(), "config", "data.json")


def _deep_copy_default() -> dict:
    """返回默认结构的深拷贝。"""
    return json.loads(json.dumps(DEFAULTS))


def load() -> dict:
    """读取配置；文件缺失/损坏/缺字段时返回（补全的）默认结构。"""
    merged = _deep_copy_default()
    try:
        with open(data_path(), "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return merged
    if not isinstance(raw, dict):
        return merged
    for key in merged:
        if key in raw:
            merged[key] = raw[key]
    cfg = merged["config"]
    raw_cfg = raw.get("config")
    if isinstance(raw_cfg, dict):
        for key in cfg:
            if key in raw_cfg:
                cfg[key] = raw_cfg[key]
    return merged


def save(data: dict) -> None:
    """写入配置（自动建目录；失败静默，不阻塞主流程）。"""
    try:
        path = data_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
