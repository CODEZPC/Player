"""主题（配色方案）—— 内置默认主题 + `_internal/theme/**/*.json` 可编辑主题。

## 主题来源（V1.15.4）

1. **内置默认主题「星夜蓝」**（key = `dark`）：写死在本模块里，
   **不可被 json 覆盖或删除**，永远可选 —— 保证任何情况下都有一个可用配色。
2. **`_internal/theme/**/*.json`**：一个文件一套主题，用户可任意增删改。
   - 可用**子文件夹**整理（任意层级，V1.15.10）：如 `theme/Genshin/durin.json`；
   - **key = 相对 theme 目录的路径（`/` 分隔，不含 `.json`）**，
     如 `Genshin/durin`、`内置/green`（不同文件夹可以同名，靠路径区分）；
   - 文件内必须有 `name` 字段（显示名）；**缺 `name` 的文件直接跳过**；
   - 其余颜色字段若缺失或值非法，**该主题仍会出现在下拉列表里**，
     但选中时会弹窗列出缺失/无效的字段并拒绝保存（用户约定）。

### json 格式

```json
{
  "name": "浅色",
  "description": "一句描述（可选，可用 \\n 换行，V1.15.9）",
  "bg": "#F2F4F7",
  "fg": "#23272E",
  "accent": "#2F6FE0",
  "subtle": "#DBE1E9",
  "...": "（共 21 个颜色字段，见 FIELDS）"
}
```

## 生效时机

颜色是各 UI 模块在**导入时**通过 `from theme import BG_COLOR, ...` 捕获成自己的
模块级常量的，已创建的控件不会自己变色 → **换主题必须重启**。
因此 `main.py` 必须在 `import app` / `import splash` 之前调用 `apply()`。

⚠ 本模块顶部**不得** `import app`（app 会 import 本模块，循环导入）。
"""

import json
import os

DEFAULT_THEME = "dark"
BUILTIN_NAME = "星夜蓝"
# 内置主题的描述（V1.15.9：主题选择界面的预览侧左下显示）
BUILTIN_DESCRIPTION = "不熄的星辉·星夜蓝\n「启自夜幕，映于星海」"

# json 里必须提供的颜色字段（顺序即缺失提示里的顺序）
FIELDS: tuple[str, ...] = (
    "bg", "fg", "accent", "subtle",
    "translation", "missing", "entry_bg", "accent_dark",
    "danger_bg", "danger_fg", "success_bg", "success_fg",
    "disabled_fg", "footer_fg",
    "dialog_info_bg",
    "dialog_success_bg", "dialog_success_fg",
    "dialog_warning_bg", "dialog_warning_fg",
    "dialog_error_bg", "dialog_error_fg",
)

# ===========================================================================
# 内置默认主题（星夜蓝，不可删除/覆盖）
# ===========================================================================

BUILTIN_PALETTE: dict[str, str] = {
    "bg": "#23272E", "fg": "#C8C8C8",
    "accent": "#6FA3FF", "subtle": "#3A3F46",
    "translation": "#9AA0A6", "missing": "#6A7078",
    "entry_bg": "#2B2F37", "accent_dark": "#1F3A8A",
    "danger_bg": "#6B1010", "danger_fg": "#FF7777",
    "success_bg": "#2E7D32", "success_fg": "#C8F0C8",
    "disabled_fg": "#666C74", "footer_fg": "#6E747C",
    "dialog_info_bg": "#242B33",
    "dialog_success_bg": "#1E2F26", "dialog_success_fg": "#4CAF50",
    "dialog_warning_bg": "#332C1C", "dialog_warning_fg": "#FFD54F",
    "dialog_error_bg": "#331F1F", "dialog_error_fg": "#FF5555",
}

# ===========================================================================
# 运行时状态（由 scan() 重建）
# ===========================================================================

PALETTES: dict[str, dict[str, str]] = {}   # key → 完整可用的调色板
LABELS: dict[str, str] = {}                # key → 显示名
DESCRIPTIONS: dict[str, str] = {}          # key → 主题描述（V1.15.9，可选）
FOLDERS: list[str] = []                    # 所有子文件夹（相对 theme 目录，"/" 分隔，V1.15.10）
ORDER: list[str] = []                      # 下拉框/列表顺序（内置在最前）
INCOMPLETE: dict[str, list[str]] = {}      # key → 缺失或无效的字段
LOAD_ERRORS: list[str] = []                # 扫描时被跳过的文件及原因
CONFIG_ERROR = ""                          # 启动时配置的主题不可用 → 提示文本

# 当前生效颜色（由 apply() 覆盖）
CURRENT = DEFAULT_THEME

BG_COLOR = BUILTIN_PALETTE["bg"]
FG_COLOR = BUILTIN_PALETTE["fg"]
ACCENT_COLOR = BUILTIN_PALETTE["accent"]
SUBTLE_COLOR = BUILTIN_PALETTE["subtle"]
TRANSLATION_COLOR = BUILTIN_PALETTE["translation"]
MISSING_FG = BUILTIN_PALETTE["missing"]
ENTRY_BG = BUILTIN_PALETTE["entry_bg"]
ACCENT_DARK = BUILTIN_PALETTE["accent_dark"]
DANGER_BG = BUILTIN_PALETTE["danger_bg"]
DANGER_FG = BUILTIN_PALETTE["danger_fg"]
SUCCESS_BG = BUILTIN_PALETTE["success_bg"]
SUCCESS_FG = BUILTIN_PALETTE["success_fg"]
DISABLED_FG = BUILTIN_PALETTE["disabled_fg"]
FOOTER_FG = BUILTIN_PALETTE["footer_fg"]
DIALOG_INFO_BG = BUILTIN_PALETTE["dialog_info_bg"]
DIALOG_SUCCESS_BG = BUILTIN_PALETTE["dialog_success_bg"]
DIALOG_SUCCESS_FG = BUILTIN_PALETTE["dialog_success_fg"]
DIALOG_WARNING_BG = BUILTIN_PALETTE["dialog_warning_bg"]
DIALOG_WARNING_FG = BUILTIN_PALETTE["dialog_warning_fg"]
DIALOG_ERROR_BG = BUILTIN_PALETTE["dialog_error_bg"]
DIALOG_ERROR_FG = BUILTIN_PALETTE["dialog_error_fg"]


# ===========================================================================
# 主题目录与扫描
# ===========================================================================

def theme_dir() -> str:
    """主题目录（`_internal/theme`，开发/打包环境各自解析）。"""
    try:
        import utils
        return utils.resource_path("theme")
    except Exception:                     # 极端情况：退回当前工作目录
        return os.path.join(os.getcwd(), "_internal", "theme")


def ensure_theme_dir() -> str:
    """确保主题目录存在并返回路径（首次运行自动创建，便于用户放 json）。"""
    path = theme_dir()
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _is_color(value: object) -> bool:
    """是否为合法的 `#RRGGBB` 颜色字符串。"""
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        return False
    try:
        int(value[1:], 16)
    except ValueError:
        return False
    return True


def is_color(value: object) -> bool:
    """公开版 `_is_color`（V1.15.11：主题编辑器校验用）。"""
    return _is_color(value)


def _read_file(path: str) -> tuple[dict | None, str]:
    """读取一个主题 json：返回 `(数据或 None, 错误说明)`。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception as exc:              # json 损坏 / 权限等
        return None, f"读取失败：{exc}"
    if not isinstance(data, dict):
        return None, "内容不是 JSON 对象"
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        # 用户约定：缺 name 字段直接跳过
        return None, "缺少 name 字段"
    return data, ""


def path_of(key: object) -> str:
    """主题 key → 对应的 json 文件路径（V1.15.10：key 可用 `/` 表示子文件夹）。

    例：`path_of("Genshin/durin")` → `<theme_dir>/Genshin/durin.json`。
    """
    parts = [p for p in str(key).replace("\\", "/").split("/") if p]
    if not parts:
        return os.path.join(theme_dir(), DEFAULT_THEME + ".json")
    return os.path.join(theme_dir(), *parts) + ".json"


def skin_path(key: object) -> str:
    """主题 key → 同名按钮皮肤 zip 路径（V1.15.13：与 json 同目录同名）。

    例：`skin_path("Genshin/durin")` → `<theme_dir>/Genshin/durin.zip`。
    """
    return os.path.splitext(path_of(key))[0] + ".zip"


def folders() -> list[str]:
    """所有子文件夹（相对 theme 目录的路径，"V1.15.10）：含空文件夹。"""
    return list(FOLDERS)


def scan() -> None:
    """递归扫描主题目录，重建
    `PALETTES / LABELS / DESCRIPTIONS / INCOMPLETE / FOLDERS / ORDER / LOAD_ERRORS`。

    V1.15.10：`_internal/theme` 下可用子文件夹（任意层级）整理主题；
    主题 key = 相对 theme 目录的路径（`/` 分隔、不含 `.json`）。
    空文件夹也会进 `FOLDERS`（主题界面要显示它们）。
    幂等；不改变 `CURRENT` 与当前生效颜色（换色只在 `apply()` 里做）。
    """
    global LOAD_ERRORS
    PALETTES.clear()
    LABELS.clear()
    DESCRIPTIONS.clear()
    INCOMPLETE.clear()
    FOLDERS.clear()
    ORDER.clear()
    LOAD_ERRORS = []

    # 内置默认主题永远第一
    PALETTES[DEFAULT_THEME] = dict(BUILTIN_PALETTE)
    LABELS[DEFAULT_THEME] = BUILTIN_NAME
    DESCRIPTIONS[DEFAULT_THEME] = BUILTIN_DESCRIPTION
    ORDER.append(DEFAULT_THEME)

    folder = ensure_theme_dir()
    entries: list[tuple[str, str]] = []      # (key, 文件路径)
    try:
        for root_dir, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            rel_root = os.path.relpath(root_dir, folder).replace(os.sep, "/")
            if rel_root == ".":
                rel_root = ""
            if rel_root:
                FOLDERS.append(rel_root)
            for filename in sorted(filenames):
                if not filename.lower().endswith(".json"):
                    continue
                rel = f"{rel_root}/{filename}" if rel_root else filename
                entries.append((rel[:-5], os.path.join(root_dir, filename)))
    except OSError:
        entries = []
    entries.sort(key=lambda item: item[0])
    FOLDERS.sort()

    for key, path in entries:
        data, err = _read_file(path)
        if data is None:
            LOAD_ERRORS.append(f"{key}.json：{err}")
            continue
        if key.lower() == DEFAULT_THEME.lower():
            LOAD_ERRORS.append(f"{key}.json：key 与内置主题冲突，已忽略")
            continue
        if key in LABELS:
            LOAD_ERRORS.append(f"{key}.json：key 重复，已忽略")
            continue

        LABELS[key] = str(data["name"]).strip()
        ORDER.append(key)
        # 主题描述（V1.15.9）：可选字段，非字符串/空 → 视为无描述（不参与完整性校验）
        desc = data.get("description")
        if isinstance(desc, str) and desc.strip():
            DESCRIPTIONS[key] = desc.strip()

        missing: list[str] = []
        palette: dict[str, str] = {}
        for field in FIELDS:
            value = data.get(field)
            if _is_color(value):
                palette[field] = str(value)
            else:
                missing.append(field)
        if missing:
            # 仍出现在下拉里，但选中时弹窗报错、拒绝保存
            INCOMPLETE[key] = missing
        else:
            PALETTES[key] = palette


# 导入即扫描一次（`main.py` 的 apply() 之前还会再扫一次，幂等）
scan()


# ===========================================================================
# 查询
# ===========================================================================

def names() -> list[str]:
    """可用主题 key 列表（内置默认在最前，其余按 key（相对路径）排序）。"""
    return list(ORDER)


def is_valid(name: object) -> bool:
    """是否为已枚举到的主题（含字段不完整的）。"""
    return isinstance(name, str) and name in LABELS


def is_complete(name: object) -> bool:
    """字段是否齐全、可以真正使用。"""
    return isinstance(name, str) and name in PALETTES


def missing_fields(name: object) -> list[str]:
    """该主题缺失/无效的字段（完整主题返回空列表）。"""
    if not isinstance(name, str):
        return list(FIELDS)
    if name in PALETTES:
        return []
    return list(INCOMPLETE.get(name, FIELDS))


def label(name: object) -> str:
    """主题展示名（未知则回退内置默认主题）。"""
    return LABELS.get(str(name), LABELS[DEFAULT_THEME])


def description(name: object) -> str:
    """主题描述（`description` 字段；没有则返回空串，V1.15.9）。"""
    return DESCRIPTIONS.get(str(name), "")


def format_fields(fields: object) -> str:
    """把字段名列表排成多行（每行 6 个），便于弹窗里阅读。"""
    items = [str(f) for f in (fields or [])]
    return "\n".join("、".join(items[i:i + 6]) for i in range(0, len(items), 6))


def inspect_file(path: str) -> dict:
    """检查任意路径下的主题 json 文件（V1.15.6：导入前 / 界面校验用）。

    返回 dict：
      - `key`：文件名（不含 `.json`）
      - `name`：显示名（不可用时为 `""`）
      - `missing`：缺失/无效的颜色字段列表
      - `error`：结构性错误说明（读不了 / 非 JSON 对象 / 缺 name），空串=结构可用
    `error` 非空 → 文件不可用（不能进列表）；`error` 为空但 `missing` 非空 →
    可导入，但属于「不可用主题」（预览侧会列出缺失字段）。
    """
    key = os.path.splitext(os.path.basename(path))[0]
    data, err = _read_file(path)
    if data is None:
        return {"key": key, "name": "", "missing": list(FIELDS), "error": err}
    missing = [f for f in FIELDS if not _is_color(data.get(f))]
    return {"key": key, "name": str(data["name"]).strip(),
            "missing": missing, "error": ""}



def key_of(label_text: object) -> str:
    """由展示名反查 key（未知则回退内置默认主题）。"""
    for key, text in LABELS.items():
        if text == label_text:
            return key
    return DEFAULT_THEME


def resolve(name: object) -> str:
    """把任意输入规范成已枚举的主题 key（字段不完整也算，便于提示）。"""
    return str(name) if is_valid(name) else DEFAULT_THEME


def effective(name: object) -> str:
    """把任意输入规范成**可实际使用**的主题 key（不可用则回退内置默认）。"""
    key = resolve(name)
    return key if key in PALETTES else DEFAULT_THEME


# ===========================================================================
# 应用
# ===========================================================================

def apply(name: object) -> str:
    """应用主题：把调色板写入本模块的全局颜色常量，返回实际生效的 key。

    **必须在 `import app` / `import splash` 之前调用**（颜色在模块导入时被捕获）。
    若配置里的主题不存在或字段不全 → 回退内置默认，并把原因写入 `CONFIG_ERROR`
    供主界面启动后提示。
    """
    global CONFIG_ERROR
    scan()
    CONFIG_ERROR = ""

    requested = str(name) if isinstance(name, str) else ""
    key = effective(requested)
    if requested and requested != key:
        if is_valid(requested):
            miss = format_fields(INCOMPLETE.get(requested) or [])
            CONFIG_ERROR = (f"配置的主题「{LABELS[requested]}」缺少或包含无效字段：\n"
                            f"{miss}\n\n已临时改用内置主题「{BUILTIN_NAME}」，"
                            f"请修正 {path_of(requested)}")
        else:
            CONFIG_ERROR = (f"配置的主题「{requested}」在 theme 目录中不存在。\n"
                            f"已临时改用内置主题「{BUILTIN_NAME}」。")

    palette = PALETTES[key]
    globals().update({
        "CURRENT": key,
        "BG_COLOR": palette["bg"],
        "FG_COLOR": palette["fg"],
        "ACCENT_COLOR": palette["accent"],
        "SUBTLE_COLOR": palette["subtle"],
        "TRANSLATION_COLOR": palette["translation"],
        "MISSING_FG": palette["missing"],
        "ENTRY_BG": palette["entry_bg"],
        "ACCENT_DARK": palette["accent_dark"],
        "DANGER_BG": palette["danger_bg"],
        "DANGER_FG": palette["danger_fg"],
        "SUCCESS_BG": palette["success_bg"],
        "SUCCESS_FG": palette["success_fg"],
        "DISABLED_FG": palette["disabled_fg"],
        "FOOTER_FG": palette["footer_fg"],
        "DIALOG_INFO_BG": palette["dialog_info_bg"],
        "DIALOG_SUCCESS_BG": palette["dialog_success_bg"],
        "DIALOG_SUCCESS_FG": palette["dialog_success_fg"],
        "DIALOG_WARNING_BG": palette["dialog_warning_bg"],
        "DIALOG_WARNING_FG": palette["dialog_warning_fg"],
        "DIALOG_ERROR_BG": palette["dialog_error_bg"],
        "DIALOG_ERROR_FG": palette["dialog_error_fg"],
    })
    return key
