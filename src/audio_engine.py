"""音频播放引擎。

唯一后端：sounddevice + soundfile + numpy 流式播放，支持倍速（简单变速 / 保音高）与音量。
V1.10.0：移除 pygame 兜底后端——sounddevice 不可用时后端为 none（不播放）。
"""

import os
import re
import threading

# PEP 810 延迟导入（Python 3.15+，V1.9.0）：语句本身零开销、不加载模块，
# 首次访问时才真正导入——主窗口构建不再等待 numpy / sounddevice 等重量级导入。
# 限制：lazy 只能出现在模块顶层（不能放 try/except 或函数内），
# 因此可用性探测改为「首次调用的探测函数 + 结果缓存」（见下方 _sd_available 等）。
lazy import numpy as np
lazy import sounddevice as sd
lazy import soundfile as sf
lazy from mutagen import File as MutagenFile

# ---- 后端可用性探测（结果缓存：None = 尚未探测）----
_sd_state: bool | None = None
_mutagen_state: bool | None = None


def _sd_available() -> bool:
    """sounddevice 是否可用（首次调用触发真实导入并查询输出设备）。

    模块/依赖缺失（ImportError）→ 缓存 False（永久）；
    其他异常（如设备查询瞬态失败）→ 不缓存，之后可重试（V1.9.2）。
    """
    global _sd_state
    if _sd_state is None:
        try:
            sd.query_devices(kind="output")
            _sd_state = True
        except ImportError:
            _sd_state = False
        except Exception:
            return False
    return _sd_state


def _mutagen_available() -> bool:
    """mutagen 是否可用（首次调用触发真实导入）。

    ImportError 缓存 False（永久）；其他异常不缓存（V1.9.2）。
    """
    global _mutagen_state
    if _mutagen_state is None:
        try:
            _ = MutagenFile
            _mutagen_state = True
        except ImportError:
            _mutagen_state = False
        except Exception:
            return False
    return _mutagen_state


# 音轨号标签的常见键名
_TRACK_TAG_KEYS = ("tracknumber", "track", "trck")
_TRACK_NUMBER_RE = re.compile(r"\d+")

# ---- 解码垫片与解码缓冲（V1.15.5）----
# libsndfile 1.2.2 解码某些 MP3 时，**每一次读调用**开头都会给出约 1 个 MP3 帧
# （实测最多约 1900 样本）的错乱数据 —— 与是否 seek 无关：纯顺序的 1024 帧小块
# 连读同样会坏（实测 test\音频样本.mp3 有 66% 样本错）。规避办法：读之前先多退
# `_SEEK_PAD` 个样本，用**同一次**读调用把「垫片 + 目标」一起读出来，再丢掉垫片。
# 无损格式（WAV / FLAC）seek 精确，不需要垫片（`_seek_pad_for` 返回 0）。
_SEEK_PAD = 8192          # 垫片样本数（≈ 7 个 44.1k MP3 帧，实测只需 ≤1900）
_BUFFER_SECONDS = 0.5     # 解码缓冲一次预解码的时长（秒）


def _seek_pad_for(sf_obj) -> int:
    """该文件是否需要解码垫片（MPEG/MP3 → `_SEEK_PAD`，无损 → 0）。"""
    try:
        sub = (sf_obj.subtype or "").upper()
        fmt = (sf_obj.format or "").upper()
    except Exception:
        return 0
    return _SEEK_PAD if (sub.startswith("MPEG") or fmt == "MP3") else 0


# ---------------------------------------------------------------------------
# 相位声码器（保音高时间伸缩）
# ---------------------------------------------------------------------------

class PhaseVocoder:
    """流式相位声码器：时间伸缩（变速不变调）。

    factor = 输出长度 / 输入长度：
      - 倍速 s 播放且保音高 → 需把原音频压缩 1/s 倍 → factor = 1 / s。
    采用 STFT + 相位累加的经典相位声码器，逐声道独立处理。
    """

    def __init__(self, channels: int, factor: float,
                 fft: int = 2048, ha: int = 512):
        self.ch = channels
        self.factor = factor
        self.N = fft
        self.Ha = ha
        self.Hs = max(1, round(ha * factor))
        self.nf = fft // 2 + 1
        self._win = np.hanning(fft).astype(np.float32)
        self._omega = (2 * np.pi * ha *
                       np.arange(self.nf, dtype=np.float64)[:, None] / fft)
        self.reset()

    def reset(self) -> None:
        """重置全部状态（seek/换曲时调用）。"""
        self._ana_phase = np.zeros((self.ch, self.nf), dtype=np.float64)
        self._syn_phase = np.zeros((self.ch, self.nf), dtype=np.float64)
        self._started = False
        self._in_tail = np.empty((0, self.ch), dtype=np.float32)
        self._ola = np.empty((0, self.ch), dtype=np.float32)
        self._base = 0
        self._k = 0  # 全局合成帧索引（跨 process 调用保持）

    def process(self, x: np.ndarray) -> np.ndarray:
        """输入一段音频 (n, ch)，返回时间伸缩后的输出 (m, ch)。

        内部维护输入尾部缓冲，保证跨块处理时帧位置连续对齐。
        """
        data = (np.concatenate([self._in_tail, x], axis=0)
                if len(self._in_tail) else x)
        n = len(data)
        pos = 0
        N, Ha, Hs = self.N, self.Ha, self.Hs
        win = self._win
        omega = self._omega

        while pos + N <= n:
            frame = data[pos:pos + N].astype(np.float32)
            X = np.fft.rfft(frame * win[:, None], axis=0)
            mag = np.abs(X)
            phase = np.angle(X)
            if self._started:
                delta = phase - self._ana_phase - omega
                delta = np.mod(delta + np.pi, 2 * np.pi) - np.pi
                self._syn_phase = (self._syn_phase
                                   + omega * (Hs / Ha) + delta * (Hs / Ha))
            else:
                self._syn_phase = phase.copy()
                self._started = True
            self._ana_phase = phase.copy()

            syn = np.real(np.fft.irfft(
                mag * np.exp(1j * self._syn_phase), N, axis=0))
            syn = syn * win[:, None]

            # 重叠相加（合成位置由全局帧索引决定）
            abs_start = self._k * Hs
            rel = abs_start - self._base
            need = rel + N
            if need > len(self._ola):
                self._ola = np.concatenate([
                    self._ola,
                    np.zeros((need - len(self._ola), self.ch),
                             dtype=np.float32)], axis=0)
            self._ola[rel:rel + N] += syn
            self._k += 1
            pos += Ha

        # 发射已完成叠加的样本（[base, k*Hs)）
        emit = max(0, min(self._k * Hs - self._base, len(self._ola)))
        out = (self._ola[:emit].copy() if emit > 0
               else np.empty((0, self.ch), dtype=np.float32))
        if emit > 0:
            self._ola = self._ola[emit:]
            self._base += emit

        self._in_tail = (data[pos:] if pos < n
                         else np.empty((0, self.ch), dtype=np.float32))
        return out


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

def _format_size(size_bytes: int) -> str:
    """将字节数格式化为人类可读的大小字符串。"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def _get_track_number(path: str) -> str:
    """从音频文件的元数据中读取音轨号。"""
    if not _mutagen_available():
        return "不可用"
    try:
        audio = MutagenFile(path, easy=True)
    except Exception:
        return "读取失败"
    if not audio or not audio.tags:
        return "无标签"
    tags = {key.lower(): value for key, value in audio.tags.items()}
    for key in _TRACK_TAG_KEYS:
        if key not in tags:
            continue
        values = tags.get(key)
        if not values:
            continue
        raw = str(values[0]) if isinstance(values, (list, tuple)) else str(values)
        match = _TRACK_NUMBER_RE.search(raw)
        if match:
            return match.group(0)
    return "无"


# ---------------------------------------------------------------------------
# AudioEngine
# ---------------------------------------------------------------------------

class AudioEngine:
    """音频播放引擎。

    唯一后端 sounddevice（流式，支持倍速/保音高/音量）；不可用时不播放（V1.10.0 移除 pygame 兜底）。
    """

    def __init__(self) -> None:
        self._ready = False
        self._current_path: str | None = None
        # 后端：pending = 尚未探测（V1.9.0 起构造时不再探测，
        # 避免启动路径加载 numpy / sounddevice 等重量级模块）
        self.backend = "pending"
        self._probed = False

        # sounddevice 后端状态
        self._sf = None          # soundfile.SoundFile
        self._stream = None      # sounddevice.OutputStream
        self._lock = threading.Lock()
        self._sr = 0
        self._ch = 2
        self._total_frames = 0
        self._pos_frames = 0.0   # 源采样位置（浮点，允许插值）
        self._paused = False
        self._eof = False
        self._speed = 1.0
        self._volume = 1.0
        self._balance = 0.0   # 声道平衡：-1 全左 ~ +1 全右
        self._gain = 1.0      # 响度增益（前置放大）：0 ~ 2
        self._pitch_fix = False
        self._pitch_shift = 0.0  # 音高移调（半音，-12 ~ +12，0=原始；变调不变速）
        self._pv: PhaseVocoder | None = None
        self._pv_spill = None     # numpy 数组，首次 load/seek 时创建（延迟 numpy 导入）
        # 解码缓冲（V1.15.5）：一次预解码一小段，回调只从缓冲切片（见 _read_range）
        self._buf = None          # numpy 数组，起点 = _buf_start
        self._buf_start = 0
        self._seek_pad = 0        # MPEG 需要垫片，无损为 0（见 _SEEK_PAD）

        # 不在此探测后端：等后台预热完成后由 app 回调 probe()（或首次播放时同步探测）

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------

    def probe(self) -> None:
        """探测并选择音频后端（幂等：成功后不再重复探测）。

        V1.9.0：构造不再探测——主窗口显示后由后台预热回调触发；若用户抢先
        播放，load() 也会同步探测一次（此时重量级模块多半已就绪）。
        V1.9.2：探测失败不再永久锁定——仅成功（`_ready`）时幂等；瞬态失败
        可由后续 probe()（预热回调 / 再次 load）重试。
        V1.10.0：移除 pygame 回退——结果只有 sounddevice 或 none。
        """
        if self._ready:
            return
        self._probed = True
        if _sd_available():
            self.backend = "sounddevice"
            self._ready = True
            return
        self.backend = "none"
        self._ready = False

    @property
    def ready(self) -> bool:
        """音频引擎是否可用。"""
        return self._ready

    @property
    def current_path(self) -> str | None:
        """当前加载的音频文件路径。"""
        return self._current_path

    @property
    def samplerate(self) -> int:
        """当前音频采样率。"""
        return self._sr

    @property
    def channels(self) -> int:
        """当前音频声道数。"""
        return self._ch

    # ------------------------------------------------------------------
    # 核心播放控制
    # ------------------------------------------------------------------

    def load(self, path: str) -> bool:
        """加载音频文件。

        Returns:
            bool: 加载成功返回 True，否则返回 False。
        """
        if not self._ready:
            # 未探测（pending）或曾瞬态失败：同步探测一次
            # （预热未完成时用户已开始播放的兜底；成功后 probe 幂等）
            self.probe()
        if not self._ready:
            return False
        self.stop()
        try:
            if self.backend == "sounddevice":
                with self._lock:
                    self._close_stream()
                    self._close_file()
                    self._sf = sf.SoundFile(path)
                    self._sr = self._sf.samplerate
                    self._ch = self._sf.channels
                    self._total_frames = self._sf.frames
                    self._pos_frames = 0.0
                    self._eof = False
                    self._paused = False
                    self._pv_spill = np.empty((0, self._ch), dtype=np.float32)
                    self._seek_pad = _seek_pad_for(self._sf)
                    self._buf = np.empty((0, self._ch), dtype=np.float32)
                    self._buf_start = 0
                    self._pv = (PhaseVocoder(self._ch, self._pv_factor())
                                if (self._pitch_fix
                                    or abs(self._pitch_shift) > 1e-9)
                                else None)
                    self._stream = sd.OutputStream(
                        samplerate=self._sr, channels=self._ch,
                        dtype="float32", callback=self._callback,
                        blocksize=1024)
        except Exception:
            return False
        self._current_path = path
        return True

    def play(self, start: float = 0.0) -> None:
        """从指定秒数开始播放。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            # 统一走 seek：同时重置播放位置与 EOF 标记（含 start=0）。
            # 否则上一曲自然结束后 _pos_frames 停在末尾、_eof 仍为 True，
            # start=0 时不会重置，回调直接输出静音（表现为"点击播放无反应"）。
            self.seek(start)
            self._paused = False
            if self._stream and not self._stream.active:
                self._stream.start()

    def pause(self) -> None:
        """暂停播放。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            self._paused = True

    def unpause(self) -> None:
        """恢复播放。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            self._paused = False

    def stop(self) -> None:
        """停止播放（重置到开头）。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            with self._lock:
                self._paused = True
                self._eof = False
                if self._stream:
                    try:
                        self._stream.abort()
                    except Exception:
                        pass
                if self._sf:
                    try:
                        self._sf.seek(0)
                    except Exception:
                        pass
                self._pos_frames = 0.0
                self._clear_buffer()

    def seek(self, seconds: float) -> None:
        """跳转到指定位置并继续播放。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            if self._sf is None:
                return
            with self._lock:
                frames = int(seconds * self._sr)
                frames = max(0, min(frames, max(0, self._total_frames - 1)))
                self._pos_frames = float(frames)
                self._eof = False
                self._pv_spill = np.empty((0, self._ch), dtype=np.float32)
                self._clear_buffer()
                if self._pv:
                    self._pv.reset()

    def get_position(self) -> float | None:
        """返回当前源音频位置（秒）；非 sounddevice 返回 None。"""
        if self.backend != "sounddevice" or self._sf is None:
            return None
        return self._pos_frames / self._sr

    def is_busy(self) -> bool:
        """返回当前是否处于播放状态。"""
        if not self._ready:
            return False
        if self.backend == "sounddevice":
            return bool(self._stream and self._stream.active
                        and not self._paused and not self._eof)
        return False

    # ------------------------------------------------------------------
    # 倍速 / 音量 / 保音高
    # ------------------------------------------------------------------

    def set_speed(self, speed: float) -> None:
        """设置倍速（0.01 ~ 10.0）。"""
        self._speed = max(0.01, min(10.0, float(speed)))
        if (self.backend == "sounddevice" and self._sf
                and (self._pitch_fix or abs(self._pitch_shift) > 1e-9)):
            with self._lock:
                self._pv = PhaseVocoder(self._ch, self._pv_factor())
                self._pv_spill = np.empty((0, self._ch), dtype=np.float32)

    def get_speed(self) -> float:
        """当前倍速。"""
        return self._speed

    def set_pitch_shift(self, semitones: float) -> None:
        """设置音高移调（-12 ~ +12 半音，0=原始；变调不变速）。

        仅 sounddevice 后端生效。移调非 0 时强制进入相位声码器链路，
        即使未开「保音高」也保持速度不变（读侧重采样改音高 + PV 补偿）。
        """
        self._pitch_shift = max(-12.0, min(12.0, float(semitones)))
        if self.backend == "sounddevice" and self._sf:
            with self._lock:
                self._pv = (PhaseVocoder(self._ch, self._pv_factor())
                            if (self._pitch_fix
                                or abs(self._pitch_shift) > 1e-9)
                            else None)
                self._pv_spill = np.empty((0, self._ch), dtype=np.float32)

    def get_pitch_shift(self) -> float:
        """当前音高移调（半音）。"""
        return self._pitch_shift

    def _pitch_ratio(self) -> float:
        """移调比例：2^(半音/12)。"""
        return 2.0 ** (self._pitch_shift / 12.0)

    def _pv_factor(self) -> float:
        """相位声码器因子：ratio / speed（移调 + 倍速组合）。

        读取步长 = ratio（音高 ×ratio），PV factor = ratio/speed：
        速度 = 源前进/输出 = (need×ratio)/(need×factor) = speed。
        """
        return self._pitch_ratio() / self._speed

    def set_volume(self, volume: float) -> None:
        """设置音量（0.0 ~ 1.0）。"""
        self._volume = max(0.0, min(1.0, float(volume)))

    def get_volume(self) -> float:
        """当前音量。"""
        return self._volume

    def set_balance(self, balance: float) -> None:
        """设置声道平衡（-1 全左 ~ +1 全右）。仅 sounddevice 后端生效。"""
        self._balance = max(-1.0, min(1.0, float(balance)))

    def get_balance(self) -> float:
        """当前声道平衡。"""
        return self._balance

    def set_gain(self, gain: float) -> None:
        """设置响度增益（0 ~ 3，1 为原始音量）。仅 sounddevice 后端生效。"""
        self._gain = max(0.0, min(3.0, float(gain)))

    def get_gain(self) -> float:
        """当前响度增益。"""
        return self._gain

    def set_pitch_fix(self, on: bool) -> None:
        """切换保音高模式（变速不变调）。仅 sounddevice 后端生效。"""
        self._pitch_fix = bool(on)
        if self.backend == "sounddevice" and self._sf:
            with self._lock:
                self._pv = (PhaseVocoder(self._ch, self._pv_factor())
                            if (self._pitch_fix
                                or abs(self._pitch_shift) > 1e-9)
                            else None)
                self._pv_spill = np.empty((0, self._ch), dtype=np.float32)

    def get_pitch_fix(self) -> bool:
        """当前是否处于保音高模式。"""
        return self._pitch_fix

    # ------------------------------------------------------------------
    # sounddevice 回调
    # ------------------------------------------------------------------

    def _callback(self, outdata: np.ndarray, frames: int,
                  time_info, status) -> None:
        """PortAudio 回调：输出 frames 个样本。"""
        if self._paused:
            outdata.fill(0.0)
            return
        try:
            with self._lock:
                if (self._pitch_fix or abs(self._pitch_shift) > 1e-9) \
                        and self._pv is not None:
                    self._callback_pitch(outdata, frames)
                else:
                    self._callback_simple(outdata, frames)
        except Exception:
            outdata.fill(0.0)

    def _clear_buffer(self) -> None:
        """清空解码缓冲（load / stop / seek 时调用，V1.15.5）。"""
        self._buf = (np.empty((0, self._ch), dtype=np.float32)
                     if self._sf is not None else None)
        self._buf_start = 0

    def _decode_span(self, start: int, count: int) -> np.ndarray:
        """精确解码 [start, start+count) 帧（不足补零，V1.15.5）。

        先退 `self._seek_pad` 个样本，再用**一次**读调用取回「垫片 + 目标」并丢掉
        垫片 —— 原因见 `_SEEK_PAD` 注释（MP3 每次读调用的前缀都是错乱数据）。
        """
        if count <= 0:
            return np.zeros((0, self._ch), dtype=np.float32)
        warm = max(0, start - self._seek_pad)
        skip = start - warm
        need = skip + count
        try:
            self._sf.seek(warm)
            data = self._sf.read(need, dtype="float32", always_2d=True)
        except Exception:
            return np.zeros((count, self._ch), dtype=np.float32)
        if data.ndim == 1:
            data = data[:, None]
        if data.shape[0] < need:
            data = np.concatenate(
                [data,
                 np.zeros((need - data.shape[0], self._ch),
                          dtype=np.float32)], axis=0)
        return data[skip:skip + count]

    def _read_range(self, start: int, count: int) -> np.ndarray:
        """从绝对帧位置 start 读取 count 帧（不足补零）。

        V1.15.5：改为**解码缓冲** —— 一次预解码 `_BUFFER_SECONDS` 秒，之后的
        回调直接从缓冲切片；只有缓冲装不下（跳转 / 大步长变速）才重新解码。
        配合 `_decode_span` 的垫片读法，既不逐块 seek，也不会拿到 MP3 的坏前缀。
        """
        if self._sf is None or count <= 0:
            return np.zeros((max(count, 0), self._ch), dtype=np.float32)
        start = max(0, int(start))
        if start >= self._total_frames:
            return np.zeros((count, self._ch), dtype=np.float32)

        buf = self._buf
        if buf is not None and len(buf):
            off = start - self._buf_start
            if 0 <= off and off + count <= len(buf):
                return buf[off:off + count]

        block = max(count, int(self._sr * _BUFFER_SECONDS))
        data = self._decode_span(start, block)
        self._buf = data
        self._buf_start = start
        return data[:count]

    def _read_resampled(self, start: float, count: int, step: float
                        ) -> np.ndarray:
        """从源位置 start 以步长 step 重采样读取 count 帧（线性插值，不足补零）。"""
        if self._sf is None or count <= 0:
            return np.zeros((count, self._ch), dtype=np.float32)
        if start >= self._total_frames:
            return np.zeros((count, self._ch), dtype=np.float32)
        idx = start + np.arange(count, dtype=np.float64) * step
        i0 = np.minimum(idx.astype(np.int64), self._total_frames - 1)
        i1 = np.minimum(i0 + 1, self._total_frames - 1)
        lo = int(np.floor(idx[0])) if count else 0
        hi = int(np.max(i1)) + 1
        chunk = self._read_range(lo, hi - lo)
        rel0 = i0 - lo
        rel1 = i1 - lo
        frac = (idx - i0).astype(np.float32)[:, None]
        return chunk[rel0] + (chunk[rel1] - chunk[rel0]) * frac

    def _callback_simple(self, outdata: np.ndarray, frames: int) -> None:
        """简单变速：线性插值重采样（音高随速度变化）。"""
        step = self._speed
        pos0 = self._pos_frames
        if pos0 >= self._total_frames:
            self._eof = True
            outdata.fill(0.0)
            return
        idx = pos0 + np.arange(frames, dtype=np.float64) * step
        i0 = np.minimum(idx.astype(np.int64), self._total_frames - 1)
        i1 = np.minimum(i0 + 1, self._total_frames - 1)
        start = int(np.floor(idx[0]))
        end = int(np.max(i1)) + 1
        chunk = self._read_range(start, end - start)
        rel0 = i0 - start
        rel1 = i1 - start
        a = chunk[rel0]
        b = chunk[rel1]
        frac = (idx - i0).astype(np.float32)[:, None]
        interp = a + (b - a) * frac
        outdata[:] = interp * self._volume
        self._apply_output_gain(outdata)
        self._pos_frames = pos0 + frames * step
        if self._pos_frames >= self._total_frames:
            self._eof = True

    def _callback_pitch(self, outdata: np.ndarray, frames: int) -> None:
        """变调不变速（含倍速）：读取时按移调比例重采样，再经相位声码器补偿速度。

        读取步长 = ratio（音高 ×ratio），need = frames×speed/ratio 帧；
        PV factor = ratio/speed，输出 need×factor = frames 帧 → 速度 = speed。
        """
        if self._pos_frames >= self._total_frames:
            self._eof = True
            outdata.fill(0.0)
            return
        ratio = self._pitch_ratio()
        need = int(np.ceil(frames * self._speed / ratio))
        chunk = self._read_resampled(self._pos_frames, need, ratio)
        self._pos_frames += need * ratio
        stretched = self._pv.process(chunk)
        if self._pv_spill is not None and self._pv_spill.size:
            self._pv_spill = np.concatenate([self._pv_spill, stretched],
                                            axis=0)
        else:
            self._pv_spill = stretched
        if len(self._pv_spill) >= frames:
            out = self._pv_spill[:frames]
            self._pv_spill = self._pv_spill[frames:]
            outdata[:] = out * self._volume
        else:
            n = len(self._pv_spill)
            if n:
                outdata[:n] = self._pv_spill * self._volume
            outdata[n:] = 0.0
            self._pv_spill = np.empty((0, self._ch), dtype=np.float32)
        self._apply_output_gain(outdata)

    def _apply_output_gain(self, outdata: np.ndarray) -> None:
        """对输出缓冲施加响度增益与声道平衡（原地修改）。"""
        if self._gain != 1.0:
            outdata *= self._gain
        if self._ch > 1 and abs(self._balance) > 1e-6:
            b = self._balance
            if b <= 0:
                outdata[:, 1] *= (1.0 + b)
            else:
                outdata[:, 0] *= (1.0 - b)

    # ------------------------------------------------------------------
    # 文件信息
    # ------------------------------------------------------------------

    def get_duration(self, path: str) -> float | None:
        """获取音频时长（秒）。"""
        if not self._ready:
            return None
        if self.backend == "sounddevice":
            try:
                return float(sf.info(path).duration)
            except Exception:
                return None
        return None

    @staticmethod
    def get_file_info(path: str) -> dict[str, str]:
        """获取音频文件的基本信息（不含时长，时长由 get_duration 提供）。

        Returns:
            dict: 包含「文件名」「格式」「文件大小」「音轨号」等字段。
        """
        info: dict[str, str] = {}

        info["文件名"] = os.path.basename(path)

        _, ext = os.path.splitext(path)
        info["格式"] = ext.upper() if ext else "未知"

        try:
            info["文件大小"] = _format_size(os.path.getsize(path))
        except OSError:
            info["文件大小"] = "未知"

        info["音轨号"] = _get_track_number(path)
        info["时长"] = "计算中..."
        info["歌词"] = "未知"

        return info

    # ------------------------------------------------------------------
    # 资源释放
    # ------------------------------------------------------------------

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.abort()
            except Exception:
                pass
            self._stream = None

    def _close_file(self) -> None:
        if self._sf is not None:
            try:
                self._sf.close()
            except Exception:
                pass
            self._sf = None

    def quit(self) -> None:
        """释放音频资源。"""
        if not self._ready:
            return
        if self.backend == "sounddevice":
            with self._lock:
                self._close_stream()
                self._close_file()
        self._ready = False
