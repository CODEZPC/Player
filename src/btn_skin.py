"""按钮皮肤（V1.15.13）：主题同名 zip 里的按钮边框图片，按按钮尺寸自动拼接。

主题 key 的 json 同目录同名 zip（如 `Genshin/durin.json` ↔ `Genshin/durin.zip`）
存在时生效（随主题一起，重启后生效，见 `app.LrcPlayerApp.__init__` 的
`activate(theme.CURRENT)`）。zip 内（任意层级、按 basename 找）需要的 5 张 PNG：

| 文件 | 用途 | 文件方向 |
| --- | --- | --- |
| `btn_corner.png` | 四个角（4 角共用） | 左上角 |
| `btn_longside.png` | 长边可重复段 | 上边 |
| `btn_longside_mid.png` | 长边中段 | 上方中央 |
| `btn_shortside.png` | 短边可重复段 | 左边 |
| `btn_shortside_mid.png` | 短边中段 | 左侧中央 |

拼接（左上为起点；右侧/下边按镜像同理）：

    上边：corner + longside×N + longside_mid + longside×N + corner(左右镜像)
    下边：上边整体上下镜像（含中段）
    左边：corner + shortside×M + shortside_mid + shortside×M + corner(上下镜像)
    右边：左边整体左右镜像（含中段）
    右下角：corner(左右+上下镜像)

- 中间保持透明：图片作按钮背景（`image` + `compound="center"`），原底色/文字照常显示；
- 贴图**不改变请求尺寸**：首贴时把 width/height 选项钉为贴图前的 req 像素值 → 布局与无皮肤一致（否则在 grid/uniform 挤压布局里会「请求↔实际」1px 循环抖动）；
- 按下无深度：`SkinButton` 的 bindtags 在类标签后插 `SkinButtonNoDepth`，`<Button-1>`/`<Enter>` 把 Tk 切的 sunken 同步复位为 flat（内容不偏移）；
- **不应用皮肤**：`SkinButton(..., no_skin=True)` —— 重置应用、歌词浮层的 ↓ 关闭按钮、设置里的两个 ↺ 重置按钮、打开页面的 × 关闭按钮、全窗口弹窗的按钮（保持普通样式，仍无按下深度）；
- **不应用 `btn_shortside_mid`**（V1.15.14）：`compose(..., short_mid=False)` / `attach(..., short_mid=False)` / `SkinButton(..., short_mid=False)`（**默认 False**）—— 当作该部件缺图（左右边中段不画、`btn_shortside` 重复铺满两角之间，缩放按剩余部件重算）；只有主界面「打开…」按钮传 `short_mid=True`（它够高）；全窗口弹窗的整窗背景也用 `short_mid=True`；
- **全局开关**（V1.15.15）：`set_enabled(on)`（默认开）→ 停用时 `attach` 直接返回 False、`_apply`/`_on_configure` 不动；`suspend_tree(root)` 遍历控件树：已贴皮肤的控件 `image=""` 并按 `st["orig"]`（首贴前记下的 padx/pady/bd/highlightthickness/width/height/compound/relief）还原；`resume_tree(root)` 对 `SkinButton`（非 `no_skin`）重新 attach / 重设状态并发起 `_apply`（「外观 → 按钮皮肤」立即生效用）；
- 尺寸不能被中段整除（剩余像素）→ **拉伸中段**（`*_mid`）填满，两侧可重复段保持原尺寸；
- 部件比按钮还大（放不下整幅拼图）→ **先按比例把各部件缩到刚好能放进按钮，再按按钮尺寸满幅拼接**（边框描住按钮四边；旧做法是整幅缩小居中，会在两侧留白 → 不贴合）；
- **小按钮**（整幅缩放后角高不足 10px，约按钮高 < 26px）→ **只保留四角**（四角按 `min(宽/(2·角宽), 高/(2·角高))` 撑满按钮四角，中间透明；不再挤边条与中段）；
- zip 缺某张图 → **该部件不画**（留透明），其余照常。

对外：`activate(key)`（启动时激活）、`attach(widget, zip_path=None, short_mid=False)`（给
Button/Label 挂自动皮肤；预览可传别的 zip）、`SkinButton`（自动皮肤版 tk.Button，
可选 `no_skin` / `short_mid`）、`is_active()` / `active_zip()`、
`set_enabled(on)` / `is_enabled()` / `suspend_tree(root)` / `resume_tree(root)`（V1.15.15 开关）。
"""

import os
import tkinter as tk
import zipfile

# zip 里需要的 5 个文件名（小写比较）
_PIECES = (
    "btn_corner.png",
    "btn_longside.png",
    "btn_longside_mid.png",
    "btn_shortside.png",
    "btn_shortside_mid.png",
)

# 小按钮阈值：整幅缩放后角高 < 10px（约按钮高 < 26px）→ 只保留四角
_CORNER_ONLY_H = 10

# 按下无深度（V1.15.13）：Tk 库的 tk::ButtonDown / tk::ButtonEnter 会把 -relief 切到
# sunken（内容向右下偏移 1px 的「深度」）→ 在类绑定之后插一个 bindtag，同步把
# relief 恢复为 flat（发生在重绘前，无闪烁）。
_NO_DEPTH_TAG = "SkinButtonNoDepth"

_ACTIVE_ZIP: str | None = None       # 启动时激活的皮肤 zip（主题同名 zip）
_ENABLED: bool = True                # 全局皮肤开关（V1.15.15：外观 → 按钮皮肤，默认开）
_ASSET_CACHE: dict = {}              # (zip路径, mtime, size) -> _Assets | None
_SCALED_CACHE: dict = {}             # (id(assets), s) -> (assets, 缩放后的 _Assets)
_IMAGE_CACHE: dict = {}              # (zip路径, w, h) -> PIL.Image
_PHOTO_CACHE: dict = {}              # (zip路径, tk, w, h) -> PhotoImage
_PIL_MODULES = None                  # (Image, ImageOps, ImageTk) 延迟导入


def _pil():
    """延迟导入 PIL（仅真的有皮肤 zip 时才加载，不影响无皮肤启动速度）。"""
    global _PIL_MODULES
    if _PIL_MODULES is None:
        from PIL import Image, ImageOps, ImageTk
        _PIL_MODULES = (Image, ImageOps, ImageTk)
    return _PIL_MODULES


def _resample(Image):
    """Pillow 新旧的缩放滤镜常量兼容。"""
    try:
        return Image.Resampling.LANCZOS
    except Exception:
        return Image.LANCZOS


class _Assets:
    """一个 zip 的 5 张部件图（缺的为 None）。"""

    __slots__ = ("corner", "long_tile", "long_mid", "short_tile", "short_mid")

    def __init__(self) -> None:
        self.corner = None
        self.long_tile = None
        self.long_mid = None
        self.short_tile = None
        self.short_mid = None


# ===========================================================================
# 激活（启动时按主题 key 调用；此时只做路径判断，不加载图片）
# ===========================================================================

def activate(key) -> str | None:
    """按主题 key 激活按钮皮肤（同名 zip 存在才启用）；返回 zip 路径或 None。"""
    global _ACTIVE_ZIP
    _ACTIVE_ZIP = None
    try:
        import theme
        path = theme.skin_path(key)
    except Exception:
        return None
    if path and os.path.isfile(path):
        _ACTIVE_ZIP = path
    return _ACTIVE_ZIP


def deactivate() -> None:
    """停用按钮皮肤（测试/复位用）。"""
    global _ACTIVE_ZIP
    _ACTIVE_ZIP = None


def is_active() -> bool:
    return bool(_ACTIVE_ZIP)


def active_zip() -> str | None:
    return _ACTIVE_ZIP


def set_enabled(on: bool) -> None:
    """全局启用/停用皮肤（V1.15.15：外观 → 按钮皮肤；默认开）。

    只改标志，不操作已创建的控件（立即刷新用 `suspend_tree`/`resume_tree`）。
    """
    global _ENABLED
    _ENABLED = bool(on)


def is_enabled() -> bool:
    return _ENABLED


# ===========================================================================
# zip → 部件图（按 (路径, mtime, 大小) 缓存，zip 改动后自动失效）
# ===========================================================================

def _load_assets(zip_path: str) -> "_Assets | None":
    try:
        st = os.stat(zip_path)
    except OSError:
        return None
    ck = (zip_path, st.st_mtime_ns, st.st_size)
    if ck in _ASSET_CACHE:
        return _ASSET_CACHE[ck]
    assets: _Assets | None = None
    try:
        Image, _ImageOps, _ImageTk = _pil()
        found: dict = {}
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
                if name in _PIECES and name not in found:
                    with zf.open(info) as fh:
                        im = Image.open(fh)
                        im.load()
                        found[name] = im.convert("RGBA")
        if found:
            a = _Assets()
            a.corner = found.get("btn_corner.png")
            a.long_tile = found.get("btn_longside.png")
            a.long_mid = found.get("btn_longside_mid.png")
            a.short_tile = found.get("btn_shortside.png")
            a.short_mid = found.get("btn_shortside_mid.png")
            assets = a
    except Exception:
        assets = None
    if len(_ASSET_CACHE) > 64:
        _ASSET_CACHE.clear()
    _ASSET_CACHE[ck] = assets
    return assets


# ===========================================================================
# 拼接
# ===========================================================================

def _blit(canvas, img, x, y) -> None:
    """把 RGBA 图贴到 canvas (x, y)，超出边界自动裁切（alpha 合成）。"""
    if img is None:
        return
    x = int(x)
    y = int(y)
    cx0 = max(0, -x)
    cy0 = max(0, -y)
    cx1 = min(img.width, canvas.width - x)
    cy1 = min(img.height, canvas.height - y)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    if cx0 or cy0 or cx1 < img.width or cy1 < img.height:
        img = img.crop((cx0, cy0, cx1, cy1))
        x += cx0
        y += cy0
    canvas.alpha_composite(img, dest=(x, y))


def _compose_exact(assets: _Assets, W: int, H: int,
                   short_mid: bool = True):
    """在 W×H 上按完整规则拼图（W/H 已保证 ≥ 最小拼图尺寸，或正好是最小值）。

    `short_mid=False`（V1.15.14）：不应用 `btn_shortside_mid` —— 当作该部件缺图
    （左右边中段不画，`btn_shortside` 直接重复铺满两角之间）。
    """
    Image, ImageOps, _ImageTk = _pil()
    W = max(1, int(W))
    H = max(1, int(H))
    a = assets
    smid = a.short_mid if short_mid else None
    cw, ch = a.corner.size if a.corner is not None else (0, 0)
    lw, lh = a.long_tile.size if a.long_tile is not None else (0, 0)
    lmw, lmh = a.long_mid.size if a.long_mid is not None else (0, 0)
    sw, sh = a.short_tile.size if a.short_tile is not None else (0, 0)
    smw, smh = smid.size if smid is not None else (0, 0)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # ---------- 上/下边（水平） ----------
    n = max(0, (W - 2 * cw - lmw) // (2 * lw)) if lw > 0 else 0
    mid_w = max(0, W - 2 * cw - 2 * n * lw)

    def draw_h(y_tile: int, y_mid: int, flip: bool) -> None:
        tile = a.long_tile
        if flip and tile is not None:
            tile = ImageOps.flip(tile)
        if tile is not None:
            x = cw
            for _ in range(n):
                _blit(canvas, tile, x, y_tile)
                x += lw
            x = W - cw - n * lw
            for _ in range(n):
                _blit(canvas, tile, x, y_tile)
                x += lw
        if a.long_mid is not None and mid_w > 0:
            mid = a.long_mid
            if mid_w != mid.width:
                mid = mid.resize((mid_w, mid.height), _resample(Image))
            if flip:
                mid = ImageOps.flip(mid)
            _blit(canvas, mid, cw + n * lw, y_mid)

    if a.long_tile is not None or a.long_mid is not None:
        draw_h(0, 0, False)                                  # 上边
        draw_h(H - (lh or lmh), H - lmh, True)               # 下边（上下镜像）

    # ---------- 左/右边（垂直） ----------
    m = max(0, (H - 2 * ch - smh) // (2 * sh)) if sh > 0 else 0
    mid_h = max(0, H - 2 * ch - 2 * m * sh)

    def draw_v(x_tile: int, x_mid: int, mir: bool) -> None:
        tile = a.short_tile
        if mir and tile is not None:
            tile = ImageOps.mirror(tile)
        if tile is not None:
            y = ch
            for _ in range(m):
                _blit(canvas, tile, x_tile, y)
                y += sh
            y = H - ch - m * sh
            for _ in range(m):
                _blit(canvas, tile, x_tile, y)
                y += sh
        if smid is not None and mid_h > 0:
            mid = smid
            if mid_h != mid.height:
                mid = mid.resize((mid.width, mid_h), _resample(Image))
            if mir:
                mid = ImageOps.mirror(mid)
            _blit(canvas, mid, x_mid, ch + m * sh)

    if a.short_tile is not None or smid is not None:
        draw_v(0, 0, False)                                  # 左边
        draw_v(W - (sw or smw), W - smw, True)               # 右边（左右镜像）

    # ---------- 四角（最后画，压在边上） ----------
    if a.corner is not None:
        c = a.corner
        _blit(canvas, c, 0, 0)                               # 左上（原图）
        _blit(canvas, ImageOps.mirror(c), W - cw, 0)         # 右上（左右镜像）
        _blit(canvas, ImageOps.flip(c), 0, H - ch)           # 左下（上下镜像）
        _blit(canvas, ImageOps.mirror(ImageOps.flip(c)),
              W - cw, H - ch)                                # 右下（左右+上下镜像）
    return canvas


def _min_size(assets: _Assets, short_mid: bool = True) -> tuple[int, int]:
    """整幅拼图的最小尺寸：`(2·角宽+长中段宽, 2·角高+短中段高)`。

    `short_mid=False`（V1.15.14）：不应用 `btn_shortside_mid` → 最小高不含短中段
    （= 2·角高），缩放会按剩余部件重算。
    """
    cw = assets.corner.width if assets.corner is not None else 0
    ch = assets.corner.height if assets.corner is not None else 0
    lmw = assets.long_mid.width if assets.long_mid is not None else 0
    smh = (assets.short_mid.height
           if (short_mid and assets.short_mid is not None) else 0)
    return 2 * cw + lmw, 2 * ch + smh


def _scale_assets(assets: _Assets, s: float) -> _Assets:
    """把 5 张部件图按比例 s 缩小（round，每边至少 1px；s≥1 原样返回）。

    共享边同源尺寸（角高=长边高=496、角宽=短边宽=634）→ 缩放取整后仍相等。
    结果按 `(id(assets), s)` 缓存（同高度的多个按钮共用一次缩放）；值里带
    `assets` 引用，既是防 GC 也是身份校验（防 id 复用命中脏缓存）。
    """
    if s >= 1.0:
        return assets
    key = (id(assets), int(round(s * 1000000)))
    hit = _SCALED_CACHE.get(key)
    if hit is not None and hit[0] is assets:
        return hit[1]
    Image, _ImageOps, _ImageTk = _pil()
    res = _resample(Image)

    def sc(im):
        if im is None:
            return None
        nw = max(1, int(round(im.width * s)))
        nh = max(1, int(round(im.height * s)))
        if (nw, nh) == im.size:
            return im
        return im.resize((nw, nh), res)

    out = _Assets()
    out.corner = sc(assets.corner)
    out.long_tile = sc(assets.long_tile)
    out.long_mid = sc(assets.long_mid)
    out.short_tile = sc(assets.short_tile)
    out.short_mid = sc(assets.short_mid)
    if len(_SCALED_CACHE) > 128:
        _SCALED_CACHE.clear()
    _SCALED_CACHE[key] = (assets, out)
    return out


def _compose_corners(assets: _Assets, w: int, h: int):
    """小按钮：只保留四角（V1.15.14）。

    四角按 `min(宽/(2·角宽), 高/(2·角高))` 缩放（向下取整，保证两角不重叠）
    后贴在按钮四角（TR 左右镜像 / BL 上下镜像 / BR 左右+上下镜像），中间透明。
    """
    if assets.corner is None:
        return None
    Image, ImageOps, _ImageTk = _pil()
    cw0, ch0 = assets.corner.size
    if cw0 <= 0 or ch0 <= 0:
        return None
    sc = min(1.0, w / (2.0 * cw0), h / (2.0 * ch0))
    cw = max(1, int(cw0 * sc))
    ch = max(1, int(ch0 * sc))
    c = assets.corner
    if (cw, ch) != c.size:
        c = c.resize((cw, ch), _resample(Image))
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _blit(canvas, c, 0, 0)                                   # 左上
    _blit(canvas, ImageOps.mirror(c), w - cw, 0)             # 右上
    _blit(canvas, ImageOps.flip(c), 0, h - ch)               # 左下
    _blit(canvas, ImageOps.mirror(ImageOps.flip(c)),
          w - cw, h - ch)                                    # 右下
    return canvas


def compose(assets: _Assets, w: int, h: int, short_mid: bool = True):
    """按目标按钮尺寸 (w, h) 拼出边框图（PIL RGBA Image）；无可用部件返回 None。

    V1.15.14：部件比按钮大时，**先把各部件按比例缩到能放进按钮**，再按 (w, h)
    满幅拼接（边框贴住按钮四边）；不再「整幅拼好后 contain 居中」（那会在两侧
    留白 → 看起来不贴合边框）。
    V1.15.14：`short_mid=False` 时不应用 `btn_shortside_mid`（当作缺图：不画，
    且缩放按剩余部件重算）。
    """
    Image, _ImageOps, _ImageTk = _pil()
    w = max(1, int(w))
    h = max(1, int(h))
    min_w0, min_h0 = _min_size(assets, short_mid)
    if min_w0 <= 0 and min_h0 <= 0:
        return None
    if w >= min_w0 and h >= min_h0:
        return _compose_exact(assets, w, h, short_mid)
    # 先估一个缩放比例（太小会被取整撑大，循环里再微调）
    s = 1.0
    if min_w0 > 0:
        s = min(s, w / min_w0)
    if min_h0 > 0:
        s = min(s, h / min_h0)
    scaled = assets
    min_w, min_h = min_w0, min_h0
    for _ in range(5):
        scaled = _scale_assets(assets, s)
        min_w, min_h = _min_size(scaled, short_mid)
        if min_w <= w and min_h <= h:
            # 小按钮：整幅缩放后角高不足 10px → 只保留四角（V1.15.14）
            if scaled.corner is not None \
                    and scaled.corner.height < _CORNER_ONLY_H:
                corners = _compose_corners(assets, w, h)
                if corners is not None:
                    return corners
            return _compose_exact(scaled, w, h, short_mid)
        f = 1.0
        if min_w > w:
            f = min(f, w / min_w)
        if min_h > h:
            f = min(f, h / min_h)
        s *= f * 0.97
    # 兜底（极小尺寸取整始终放不下）：最小拼图等比缩小居中
    base = _compose_exact(scaled, max(1, min_w), max(1, min_h), short_mid)
    if base is None:
        return None
    scale = min(w / base.width, h / base.height, 1.0)
    if scale < 1.0:
        nw = max(1, int(round(base.width * scale)))
        nh = max(1, int(round(base.height * scale)))
        base = base.resize((nw, nh), _resample(Image))
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _blit(canvas, base, (w - base.width) // 2, (h - base.height) // 2)
    return canvas


# ===========================================================================
# 给控件挂自动皮肤
# ===========================================================================

def _photo_for(widget, zip_path: str, w: int, h: int,
               short_mid: bool = True):
    """取/造 (zip, w, h, short_mid) 的 PhotoImage（按需拼图 + 缓存）。失败返回 None。"""
    assets = _load_assets(zip_path)
    if assets is None:
        return None
    ikey = (zip_path, w, h, bool(short_mid))
    im = _IMAGE_CACHE.get(ikey)
    if im is None:
        try:
            im = compose(assets, w, h, short_mid)
        except Exception:
            im = None
        if im is None:
            return None
        if len(_IMAGE_CACHE) > 512:
            _IMAGE_CACHE.clear()
        _IMAGE_CACHE[ikey] = im
    _Image, _ImageOps, ImageTk = _pil()
    pkey = (zip_path, getattr(widget, "tk", None), w, h, bool(short_mid))
    try:
        photo = _PHOTO_CACHE.get(pkey)
    except TypeError:
        photo = None
    if photo is None:
        try:
            photo = ImageTk.PhotoImage(im, master=widget)
        except Exception:
            return None
        if len(_PHOTO_CACHE) > 512:
            _PHOTO_CACHE.clear()
        try:
            _PHOTO_CACHE[pkey] = photo
        except TypeError:
            pass
    return photo


def _apply(widget) -> None:
    st = getattr(widget, "_btn_skin_state", None)
    if st is None:
        return
    st["scheduled"] = False
    if not _ENABLED:
        return
    try:
        w = widget.winfo_width()
        h = widget.winfo_height()
    except tk.TclError:
        return
    if w <= 1 or h <= 1 or st["applied_size"] == (w, h):
        return
    photo = _photo_for(widget, st["zip"], w, h, st.get("short_mid", True))
    if photo is None:
        return
    try:
        if not st["applied"]:
            if "orig" not in st:
                # 记录贴图前的原始选项（V1.15.15：全局关掉皮肤时据此还原）
                try:
                    st["orig"] = {
                        "compound": str(widget.cget("compound")),
                        "padx": widget.cget("padx"),
                        "pady": widget.cget("pady"),
                        "bd": widget.cget("bd"),
                        "highlightthickness":
                            widget.cget("highlightthickness"),
                        "width": widget.cget("width"),
                        "height": widget.cget("height"),
                        "relief": str(widget.cget("relief")),
                    }
                except tk.TclError:
                    st["orig"] = None
            # 第一次：去掉内边距/边框；并把**请求尺寸钉在贴图前的原值**
            # （有 image 后 Tk 把 width/height 选项按像素解释 → 请求尺寸=像素值，
            # 与图片无关；必须在同一次 configure 里带上 image，否则先设 width
            # 会被按「字符数」解释）。不能留 width=height=0（那会让请求尺寸=
            # 图片尺寸=实际尺寸）：在被 grid/uniform 挤压的布局里（主题选择器
            # 「导入 / 全部展开 / 全部折叠」三按钮）会形成
            # 请求尺寸→布局→实际尺寸→新图片→新请求尺寸 的 1px 来回循环 →
            # 界面持续抖动无法操作。钉住后布局与无皮肤完全一致。
            try:
                rw = max(1, int(widget.winfo_reqwidth()))
                rh = max(1, int(widget.winfo_reqheight()))
            except tk.TclError:
                rw = rh = 1
            widget.configure(compound="center", padx=0, pady=0, bd=0,
                             highlightthickness=0, relief="flat",
                             image=photo, width=rw, height=rh)
            st["applied"] = True
        else:
            widget.configure(image=photo)
    except tk.TclError:
        return
    st["photo"] = photo
    st["applied_size"] = (w, h)


def _on_configure(widget, event) -> None:
    st = getattr(widget, "_btn_skin_state", None)
    if st is None:
        return
    if not _ENABLED:
        return
    w = int(getattr(event, "width", 0))
    h = int(getattr(event, "height", 0))
    if w <= 1 or h <= 1:
        return
    if st["size"] == (w, h) and st["applied_size"] == (w, h):
        return
    st["size"] = (w, h)
    if st["scheduled"]:
        return
    st["scheduled"] = True
    try:
        widget.after_idle(lambda wd=widget: _apply(wd))
    except tk.TclError:
        st["scheduled"] = False


def attach(widget, zip_path: str | None = None,
           short_mid: bool = False) -> bool:
    """给 tk.Button / tk.Label 挂自动按钮皮肤（首次布局后按实际尺寸贴图）。

    `zip_path` 为 None 时用当前激活的主题皮肤；预览等场景可传指定 zip。
    `short_mid`（V1.15.14）：是否应用 `btn_shortside_mid`（左右边中段装饰）；
    默认 False —— 除「打开…」按钮（`short_mid=True`）与全窗口弹窗整窗背景外，
    按钮都不应用该部件（当作缺图，缩放按剩余部件重算）。
    返回是否已挂上（zip 不存在 / 全局开关已关 → False，不绑定任何东西）。
    """
    if not _ENABLED:
        return False
    path = _ACTIVE_ZIP if zip_path is None else zip_path
    if not path or not os.path.isfile(path):
        return False
    if getattr(widget, "_skin_no_skin", False):
        return False
    if getattr(widget, "_btn_skin_state", None) is not None:
        return True
    st = {"zip": path, "size": None, "applied_size": None, "photo": None,
          "applied": False, "scheduled": False, "short_mid": bool(short_mid)}
    widget._btn_skin_state = st
    try:
        widget.bind("<Configure>",
                    lambda e, wd=widget: _on_configure(wd, e), add="+")
    except tk.TclError:
        widget._btn_skin_state = None
        return False
    return True


def _walk_widgets(root):
    """深度遍历控件树（先序）。"""
    stack = [root]
    while stack:
        w = stack.pop()
        yield w
        try:
            stack.extend(w.winfo_children())
        except tk.TclError:
            continue


def suspend(widget) -> None:
    """去掉单个控件上的皮肤并还原贴图前的选项（V1.15.15）。"""
    st = getattr(widget, "_btn_skin_state", None)
    if not st:
        return
    st["applied"] = False
    st["applied_size"] = None
    st["photo"] = None
    st["size"] = None
    st["scheduled"] = False
    try:
        widget.configure(image="")
        orig = st.get("orig")
        if orig:
            widget.configure(**orig)
    except tk.TclError:
        pass


def suspend_tree(root) -> None:
    """全局关闭皮肤：把 root 子树上已贴皮肤的控件全部还原（V1.15.15）。"""
    for w in list(_walk_widgets(root)):
        if getattr(w, "_btn_skin_state", None):
            suspend(w)


def resume_tree(root) -> None:
    """全局开启皮肤：把 root 子树上应贴皮肤的控件重新贴图（V1.15.15）。"""
    if not _ENABLED:
        return
    for w in list(_walk_widgets(root)):
        st = getattr(w, "_btn_skin_state", None)
        is_btn = isinstance(w, SkinButton)
        if is_btn and getattr(w, "_skin_no_skin", False):
            continue
        if st is None:
            if is_btn:
                try:
                    attach(w, short_mid=getattr(w, "_skin_short_mid",
                                               False))
                except Exception:
                    pass
            continue
        # 已有状态（曾贴过 / 曾被 suspend）：重置状态后重新贴图
        st["size"] = None
        st["applied_size"] = None
        st["scheduled"] = False
        try:
            _apply(w)
        except Exception:
            pass


def _no_depth_reset(event=None) -> None:
    """按下时把 Tk 切成的 sunken 浮雕立刻改回 flat（在类绑定之后同步执行）。"""
    w = getattr(event, "widget", None)
    if w is None:
        return
    try:
        if str(w.cget("relief")) != "flat":
            w.configure(relief="flat")
    except tk.TclError:
        pass


def _install_no_depth(widget) -> None:
    """给按钮的 bindtags 在类标签（Button）之后插一个复位标签（只装一次）。

    Tk 库 `<Button-1>`→tk::ButtonDown、`<Enter>`（拖回按住状态）→tk::ButtonEnter
    都会把 -relief 改成 sunken（内容右下偏移 1px）；标签绑定在类绑定之后、重绘之前
    同步跑，直接改回 flat → 按下深度为 0。
    回调注册在 _root() 上（根窗口长期存活；挂在小控件上会随控件销毁被注销）。
    """
    try:
        tags = tuple(str(t) for t in widget.bindtags())
        if _NO_DEPTH_TAG in tags:
            return
        root = widget._root()
        if not getattr(root, "_skin_no_depth_bound", False):
            root.bind_class(_NO_DEPTH_TAG, "<Button-1>", _no_depth_reset)
            root.bind_class(_NO_DEPTH_TAG, "<Enter>", _no_depth_reset)
            root._skin_no_depth_bound = True
        cls = str(widget.winfo_class())
        new_tags: list[str] = []
        for t in tags:
            new_tags.append(t)
            if t == cls:
                new_tags.append(_NO_DEPTH_TAG)
        if _NO_DEPTH_TAG not in new_tags:
            new_tags.append(_NO_DEPTH_TAG)
        widget.bindtags(tuple(new_tags))
    except tk.TclError:
        pass


class SkinButton(tk.Button):
    """自动按钮皮肤版 tk.Button（皮肤未激活时与 tk.Button 完全一致）。

    V1.15.13：所有 SkinButton 按下时「深度」为 0（`relief` 始终 flat，不切 sunken
    → 内容不偏移）；悬停/按下仍由 Tk 的 state=active 切换 activebackground。
    `no_skin=True` 的按钮不应用皮肤（保持普通样式，但仍无按下深度）。
    `short_mid=True` 才应用 `btn_shortside_mid`（V1.15.14：仅「打开…」按钮）。
    V1.15.15：`short_mid` 记在 `_skin_short_mid` 上（关闭后再开启皮肤时
    `resume_tree` 据此恢复「打开…」的短中段设置）。
    """

    def __init__(self, master=None, no_skin: bool = False,
                 short_mid: bool = False, **kwargs):
        super().__init__(master, **kwargs)
        self._skin_short_mid = bool(short_mid)
        _install_no_depth(self)
        if no_skin:
            self._skin_no_skin = True
        elif _ACTIVE_ZIP and _ENABLED:
            try:
                attach(self, short_mid=short_mid)
            except Exception:
                pass

    def configure(self, cnf=None, **kw):
        st = getattr(self, "_btn_skin_state", None)
        if st is not None and st.get("applied"):
            # 贴皮肤后 Tk 把 width/height 选项按**像素**解释（图片已按实际尺寸
            # 铺满）；旧代码用 width=7（字符数）保持文字长短不改变按钮宽度，
            # 贴图后会把按钮压成 7px → 一律忽略运行时的 width/height 重设
            if isinstance(cnf, dict):
                cnf = {k: v for k, v in cnf.items()
                       if k not in ("width", "height")}
            else:
                kw.pop("width", None)
                kw.pop("height", None)
        return super().configure(cnf, **kw)

    config = configure
