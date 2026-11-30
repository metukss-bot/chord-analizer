"""코드담기 - 유튜브에서 노래를 받아 재생하면서 코드를 보여 주는 프로그램 (윈도우용, 개인/밴드 연습용)

유튜브 주소를 복사한 뒤 [링크 붙여넣기] 를 누르면 MP3 또는 MP4(해상도 선택)로 받고,
받은 곡은 자동으로 코드를 분석합니다. 목록에서 곡을 두 번 클릭하면 재생 화면이 열리고
지금 코드와 다음 코드가 노래에 맞춰 바뀝니다. 컴퓨터에 있는 음악 파일도 넣을 수 있습니다.
'코드담기 실행.bat' 으로 실행하세요.
"""

import itertools
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import yt_dlp

try:
    import numpy as np
except Exception:
    np = None
try:
    import sounddevice as sd
except Exception:  # 소리 장치 라이브러리가 없으면 소리 없이 시간만 흐름
    sd = None

try:
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # Pillow 가 없으면 썸네일 없이 동작
    Image = ImageDraw = ImageTk = None

APP_NAME = "코드담기"
APP_DIR = Path(__file__).resolve().parent
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home())
DATA_DIR = Path(os.environ.get("CHORDAPP_DATA") or LOCAL / "ChordDamgi")
THUMB_DIR = DATA_DIR / "thumbs"
CHORD_DIR = DATA_DIR / "chords"
MODEL_DIR = DATA_DIR / "models"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
OLD_HISTORY = LOCAL / "YTDownloader" / "history.json"  # 튜브담기 기록 (처음 한 번 가져옴)
WORKER = APP_DIR / "analyze_worker.py"
MEDIA_TYPES = [("음악/영상 파일", "*.mp3 *.m4a *.wav *.flac *.ogg *.aac *.wma *.mp4 *.mkv *.webm *.mov"),
               ("모든 파일", "*.*")]
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}

BEST = "최고 화질"
RES_CHOICES = [BEST, "2160p (4K)", "1440p (2K)", "1080p", "720p", "480p", "360p"]
MP3_QUALITIES = ["320", "256", "192", "128"]
THUMB_W, THUMB_H = 96, 54

# 색상 (밝은 바탕 + 남색 포인트)
BG = "#F3F4F8"
CARD = "#FFFFFF"
LINE = "#E6E8EF"
TEXT = "#1D2130"
SUB = "#7B8194"
ACCENT = "#3D4ED8"
ACCENT_DARK = "#2E3CB3"
ACCENT_SOFT = "#E9ECFD"
HOVER = "#F5F6FD"
SELECTED = "#ECEFFD"
DANGER = "#D23C3C"
OK = "#1F8A5B"

_ids = itertools.count()


# ---------------------------------------------------------------- 공통 함수
def ffmpeg_path():
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None  # PATH 에 ffmpeg 가 있으면 yt-dlp 가 알아서 찾음


def deno_path():
    try:
        import deno

        return deno.find_deno_bin()
    except Exception:
        return None


def base_options():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,  # 재생목록 주소여도 그 영상 하나만
        "windowsfilenames": True,
        "noprogress": True,
    }
    ff = ffmpeg_path()
    if ff:
        opts["ffmpeg_location"] = ff
    dn = deno_path()
    if dn:
        opts["js_runtimes"] = {"deno": {"path": dn}}
    return opts


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, data):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def fmt_duration(sec):
    if not sec:
        return ""
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_size(n):
    if not n:
        return ""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024:.0f} KB"


def looks_like_url(text):
    text = (text or "").strip()
    if " " in text or "\n" in text:
        return False
    return bool(re.match(r"^https?://\S+$", text)) or bool(
        re.match(r"^(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/\S+$", text))


def friendly_error(e):
    msg = str(e)
    for prefix in ("ERROR: ", "[youtube] "):
        msg = msg.replace(prefix, "")
    low = msg.lower()
    if "not a bot" in low:
        hint = "유튜브가 잠시 자동 다운로드를 막았습니다. 몇 분 뒤 다시 시도해 주세요."
    elif "sign in to confirm your age" in low or "age-restricted" in low:
        hint = "연령 제한 영상이라 로그인 없이는 받을 수 없습니다."
    elif "private" in low:
        hint = "비공개 영상입니다."
    elif "unavailable" in low:
        hint = "볼 수 없는 영상입니다 (삭제됨, 지역 제한 등)."
    elif "unsupported url" in low or "is not a valid url" in low:
        hint = "유튜브 주소가 맞는지 확인해 주세요."
    elif "unable to download" in low or "timed out" in low or "getaddrinfo" in low:
        hint = "인터넷 연결을 확인해 주세요."
    else:
        hint = "실행 파일(.bat)로 다시 켜면 최신 버전으로 업데이트됩니다."
    return hint, msg[:800]


def thumb_url(info):
    if info.get("extractor_key") == "Youtube" and info.get("id"):
        return f"https://i.ytimg.com/vi/{info['id']}/mqdefault.jpg"
    return info.get("thumbnail")


def save_thumbnail(url, dest, is_audio):
    if not (url and Image):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
        img = Image.open(BytesIO(data)).convert("RGB")
        # 16:9 로 가운데 자르기
        w, h = img.size
        if w / h > 16 / 9:
            nw = int(h * 16 / 9)
            img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
        elif w / h < 16 / 9:
            nh = int(w * 9 / 16)
            img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
        W, H = THUMB_W * 3, THUMB_H * 3
        img = img.resize((W, H), Image.LANCZOS)
        # 작은 표시: 영상은 재생 삼각형, 오디오는 음표 동그라미
        d = ImageDraw.Draw(img, "RGBA")
        cx, cy = W // 2, H // 2
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=(0, 0, 0, 110) if not is_audio else (61, 78, 216, 215))
        if is_audio:
            # 음표 (♪)
            d.ellipse((cx - 16, cy + 4, cx + 2, cy + 18), fill="white")
            d.rectangle((cx - 1, cy - 20, cx + 3, cy + 12), fill="white")
            d.polygon([(cx + 3, cy - 20), (cx + 18, cy - 12), (cx + 18, cy - 5), (cx + 3, cy - 12)], fill="white")
        else:
            d.polygon([(cx - 10, cy - 17), (cx - 10, cy + 17), (cx + 19, cy)], fill=(255, 255, 255, 240))
        img = img.resize((THUMB_W, THUMB_H), Image.LANCZOS)
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        img.save(dest, "PNG")
        return str(dest)
    except Exception:
        return None


def open_path(path):
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", path])


def reveal(path):
    """탐색기에서 파일이 선택된 상태로 폴더를 엽니다. 파일이 없으면 폴더만 엽니다."""
    path = os.path.normpath(path)
    folder = os.path.dirname(path)
    if sys.platform == "win32":
        if os.path.exists(path):
            subprocess.Popen(f'explorer /select,"{path}"')
        elif os.path.isdir(folder):
            os.startfile(folder)
    elif os.path.isdir(folder):
        open_path(folder)


# ---------------------------------------------------------------- 다운로드 작업
class Downloader:
    """다운로드를 한 번에 하나씩 순서대로 처리하는 백그라운드 작업자."""

    def __init__(self, events):
        self.events = events
        self.jobs = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, item, settings):
        self.jobs.put((dict(item), dict(settings)))

    def _send(self, item_id, **fields):
        self.events.put(("update", item_id, fields))

    def _run(self):
        while True:
            item, settings = self.jobs.get()
            try:
                self._download(item, settings)
            except Exception as e:  # 어떤 오류든 목록에 표시
                hint, detail = friendly_error(e)
                self._send(item["id"], status="error", error=hint, detail=detail)

    def _download(self, item, st):
        iid, kind = item["id"], item["kind"]
        folder = st["folder"]
        os.makedirs(folder, exist_ok=True)
        self._send(iid, status="downloading", progress=0, note="정보 확인 중...")

        def hook(d):
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes", 0)
                pct = done * 100 / total if total else 0
                self._send(iid, progress=pct, note=f"받는 중 {pct:.0f}%  ·  {fmt_size(done)}")
            elif d["status"] == "finished":
                self._send(iid, progress=100, note="파일 정리 중...")

        def pp_hook(d):
            if d["status"] == "started":
                names = {"ExtractAudio": "MP3로 변환 중...", "Merger": "영상과 소리 합치는 중..."}
                if d.get("postprocessor") in names:
                    self._send(iid, progress=100, note=names[d["postprocessor"]])

        opts = base_options()
        opts["outtmpl"] = os.path.join(folder, "%(title)s.%(ext)s")
        opts["progress_hooks"] = [hook]
        opts["postprocessor_hooks"] = [pp_hook]
        height = item.get("height")
        if kind == "audio":
            opts["format"] = "ba/b"
            opts["postprocessors"] = [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                 "preferredquality": st.get("mp3_quality", "320")},
                {"key": "FFmpegMetadata"},
            ]
        else:
            if height:
                opts["format"] = f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"
            else:
                opts["format"] = "bv*+ba/b"
            # 같은 해상도면 윈도우 기본 플레이어에서 잘 열리는 H.264 + AAC 우선
            opts["format_sort"] = ["res", "vcodec:h264", "acodec:aac"]
            opts["merge_output_format"] = "mp4"

        with yt_dlp.YoutubeDL(opts) as ydl:
            # 먼저 제목/썸네일을 가져와 목록에 보여 주고, 그다음 받기
            raw = ydl.extract_info(item["url"], download=False, process=False)
            if raw.get("_type") == "playlist":
                first = next(iter(raw.get("entries") or []), None)
                if not first:
                    raise yt_dlp.utils.DownloadError("Unsupported URL: 빈 재생목록")
                raw = first
            if raw.get("_type") in (None, "video"):
                self._send(iid, title=raw.get("title") or item["url"],
                           channel=raw.get("channel") or raw.get("uploader") or "",
                           duration=raw.get("duration"),
                           webpage=raw.get("webpage_url") or item["url"])
                thumb = save_thumbnail(thumb_url(raw), THUMB_DIR / f"{iid}.png", kind == "audio")
                if thumb:
                    self._send(iid, thumb=thumb)
            self._send(iid, note="받기 시작...")
            info = ydl.process_ie_result(raw, download=True)

        if not item.get("thumb") and info.get("id"):
            thumb = save_thumbnail(thumb_url(info), THUMB_DIR / f"{iid}.png", kind == "audio")
            if thumb:
                self._send(iid, thumb=thumb)
        path = None
        for d in info.get("requested_downloads") or []:
            path = d.get("filepath") or path
        path = path or info.get("filepath")
        if kind == "audio" and path and not path.lower().endswith(".mp3"):
            mp3 = os.path.splitext(path)[0] + ".mp3"
            if os.path.exists(mp3):
                path = mp3
        size = os.path.getsize(path) if path and os.path.exists(path) else None
        if kind == "audio":
            quality, ext = f"{st.get('mp3_quality', '320')}k", "MP3"
        else:
            h, fps = info.get("height"), info.get("fps")
            quality = (f"{h}p" if h else "") + (f" · {int(round(fps))}fps" if fps else "")
            ext = (os.path.splitext(path)[1][1:] if path else "mp4").upper()
        extra = {k: v for k, v in (("title", info.get("title")),
                                   ("channel", info.get("channel") or info.get("uploader")),
                                   ("duration", info.get("duration"))) if v}
        self._send(iid, status="done", file=path, size=size, ext=ext, quality=quality,
                   progress=100, note="", finished=time.time(), **extra)


# ---------------------------------------------------------------- 코드 이름
NOTE_IDX = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6,
            "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NAMES_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
# 조옮김한 뒤 이 키(장조 기준 근음)면 플랫(b)으로 적습니다.
FLAT_KEYS = {1, 3, 5, 8, 10}
_CHORD_RE = re.compile(r"^([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?$")


def key_root(key):
    """'G' -> 7, 'Em' -> 7 (나란한조 장조 근음), 모르면 None."""
    m = _CHORD_RE.match(key or "")
    if not m or m.group(1) not in NOTE_IDX:
        return None
    r = NOTE_IDX[m.group(1)]
    return (r + 3) % 12 if m.group(2).startswith("m") else r


def transpose(label, n, key=None):
    """코드 이름을 n 반음 옮깁니다. 'N'(코드 없음)은 그대로."""
    if not label or label in ("N", "X"):
        return label
    if not n:
        return label
    m = _CHORD_RE.match(label)
    if not m or m.group(1) not in NOTE_IDX:
        return label
    kr = key_root(key)
    names = NAMES_FLAT if kr is not None and (kr + n) % 12 in FLAT_KEYS else NAMES_SHARP
    out = names[(NOTE_IDX[m.group(1)] + n) % 12] + m.group(2)
    if m.group(3) and m.group(3) in NOTE_IDX:
        out += "/" + names[(NOTE_IDX[m.group(3)] + n) % 12]
    return out


def show_chord(label):
    return "–" if label in (None, "", "N", "X") else label


def fmt_clock(sec):
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def chord_index(chords, t):
    """시간 t 에 울리는 코드의 번호 (없으면 앞 코드). 이진 탐색."""
    lo, hi = 0, len(chords) - 1
    if hi < 0:
        return -1
    if t < chords[0]["start"]:
        return -1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if chords[mid]["start"] <= t:
            lo = mid
        else:
            hi = mid - 1
    return lo


def ffmpeg_exe():
    return ffmpeg_path() or "ffmpeg"


NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def console_python():
    """분석용 파이썬: pythonw.exe 로 켜졌으면 같은 폴더의 python.exe (창은 숨김)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return sys.executable


# ---------------------------------------------------------------- 재생
class AudioPlayer:
    """곡 전체를 메모리에 풀어 두고 sounddevice 로 내보냅니다. 위치(초)를 정확히 압니다."""

    SR = 44100

    def __init__(self):
        self.data = None          # (frames, 2) int16
        self.pos = 0              # 다음에 내보낼 프레임
        self.playing = False
        self.volume = 0.9
        self.lock = threading.Lock()
        self.stream = None
        self.latency = 0.0
        self.silent = False       # 소리 장치를 못 열면 시계만 흐름
        self._t0 = None
        self._p0 = 0

    @property
    def length(self):
        return 0 if self.data is None else len(self.data)

    @property
    def duration(self):
        return self.length / self.SR

    def _ensure_stream(self):
        if self.stream is not None or self.silent:
            return
        try:
            if sd is None:
                raise RuntimeError("sounddevice 없음")
            self.stream = sd.OutputStream(samplerate=self.SR, channels=2, dtype="float32",
                                          callback=self._callback)
            self.stream.start()
            lat = self.stream.latency
            self.latency = float(lat[1] if isinstance(lat, (tuple, list)) else lat)
        except Exception:
            self.stream = None
            self.silent = True

    def _callback(self, outdata, frames, _time, _status):
        with self.lock:
            if not self.playing or self.data is None:
                outdata.fill(0)
                return
            chunk = self.data[self.pos:self.pos + frames]
            n = len(chunk)
            outdata[:n] = chunk.astype(np.float32) * (self.volume / 32768.0)
            outdata[n:] = 0
            self.pos += n
            if self.pos >= len(self.data):
                self.playing = False

    def load(self, data):
        self.stop_clock()
        with self.lock:
            self.data, self.pos, self.playing = data, 0, False
        self._ensure_stream()

    def unload(self):
        with self.lock:
            self.data, self.pos, self.playing = None, 0, False
        self.stop_clock()

    def stop_clock(self):
        self._t0 = None

    def play(self):
        if self.data is None:
            return
        with self.lock:
            if self.pos >= len(self.data):
                self.pos = 0
            self.playing = True
        if self.silent:
            self._t0, self._p0 = time.monotonic(), self.pos

    def pause(self):
        if self.silent:
            self.pos = self._silent_pos()
            self._t0 = None
        with self.lock:
            self.playing = False

    def _silent_pos(self):
        if self._t0 is None:
            return self.pos
        p = self._p0 + int((time.monotonic() - self._t0) * self.SR)
        if p >= self.length:
            self.playing, self._t0 = False, None
            p = self.length
        return p

    def seek(self, sec):
        if self.data is None:
            return
        p = int(min(max(sec, 0), self.duration) * self.SR)
        with self.lock:
            self.pos = p
        if self.silent and self.playing:
            self._t0, self._p0 = time.monotonic(), p

    def time(self):
        """지금 스피커에서 나오는 위치(초)."""
        if self.silent:
            p = self._silent_pos() if self.playing else self.pos
            if not self.playing:
                self.pos = p
            return p / self.SR
        t = self.pos / self.SR
        if self.playing:
            t -= self.latency
        return max(0.0, t)

    def close(self):
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass


def decode_for_playback(path):
    """ffmpeg 로 44.1kHz 스테레오 16비트로 풀어 numpy 배열로."""
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "2",
           "-ar", str(AudioPlayer.SR), "-f", "s16le", "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-400:] or "소리를 읽지 못했습니다.")
    raw = p.stdout[: len(p.stdout) // 4 * 4]
    return np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)


# ---------------------------------------------------------------- 코드 분석 작업
def chord_file(item_id):
    return CHORD_DIR / f"{item_id}.json"


def load_chords(item_id):
    d = read_json(chord_file(item_id), None)
    return d if isinstance(d, dict) and isinstance(d.get("chords"), list) else None


class Analyzer:
    """받은 곡을 한 곡씩 분석하는 백그라운드 작업자 (분석은 따로 프로세스로 실행)."""

    def __init__(self, events):
        self.events = events
        self.jobs = queue.Queue()
        self.pending = set()
        self.urgent = []
        self.cv = threading.Condition()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, item_id, path, first=False):
        with self.cv:
            if item_id in self.pending:
                if first and (item_id, path) not in self.urgent:
                    self.urgent.insert(0, (item_id, path))
                return
            self.pending.add(item_id)
            (self.urgent.insert(0, (item_id, path)) if first else self.jobs.put((item_id, path)))
            self.cv.notify()
        self.events.put(("update", item_id, {"chords_status": "queued", "chords_note": "분석 대기 중"}))

    def _next(self):
        with self.cv:
            while True:
                if self.urgent:
                    return self.urgent.pop(0)
                try:
                    return self.jobs.get_nowait()
                except queue.Empty:
                    self.cv.wait(0.5)

    def _run(self):
        done = set()
        while True:
            item_id, path = self._next()
            if item_id in done and chord_file(item_id).exists():
                continue  # 급하게 앞당긴 작업이 이미 끝남
            try:
                self._analyze(item_id, path)
                done.add(item_id)
            except Exception as e:
                self.events.put(("update", item_id, {"chords_status": "error",
                                                     "chords_error": str(e)[-600:]}))
            finally:
                with self.cv:
                    self.pending.discard(item_id)

    def _analyze(self, item_id, path):
        send = lambda **f: self.events.put(("update", item_id, f))
        send(chords_status="running", chords_note="코드 분석 준비 중")
        CHORD_DIR.mkdir(parents=True, exist_ok=True)
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, CHORDENGINE_MODEL_DIR=str(MODEL_DIR), PYTHONIOENCODING="utf-8")
        flags = NO_WINDOW
        if sys.platform == "win32":
            flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS  # 재생이 끊기지 않게
        out = chord_file(item_id)
        proc = subprocess.Popen([console_python(), str(WORKER), path, str(out)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags,
                                text=True, encoding="utf-8", errors="replace")
        err = []
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()
        t0 = time.time()
        for line in proc.stdout:
            if line.startswith("STAGE "):
                send(chords_note=line[6:].strip())
        proc.wait()
        if proc.returncode != 0 or not out.exists():
            tail = "".join(err)[-600:].strip()
            raise RuntimeError(tail or f"분석 프로그램이 멈췄습니다 (코드 {proc.returncode}).")
        d = load_chords(item_id) or {}
        send(chords_status="done", chords_key=d.get("key"), chords_bpm=d.get("bpm"),
             chords_engine=d.get("engine"), chords_note="", chords_error="",
             chords_secs=round(time.time() - t0))


def make_local_thumb(dest, title, is_video):
    """컴퓨터에서 넣은 파일용 썸네일: 남색 바탕에 음표/재생 표시."""
    if not Image:
        return None
    try:
        W, H = THUMB_W * 3, THUMB_H * 3
        img = Image.new("RGB", (W, H), (61, 78, 216))
        d = ImageDraw.Draw(img, "RGBA")
        for i in range(H):  # 위에서 아래로 살짝 어두워지는 바탕
            d.line([(0, i), (W, i)], fill=(30, 40, 120, int(120 * i / H)))
        cx, cy = W // 2, H // 2
        if is_video:
            d.polygon([(cx - 14, cy - 24), (cx - 14, cy + 24), (cx + 26, cy)], fill="white")
        else:
            d.ellipse((cx - 24, cy + 6, cx + 3, cy + 27), fill="white")
            d.rectangle((cx - 2, cy - 30, cx + 4, cy + 18), fill="white")
            d.polygon([(cx + 4, cy - 30), (cx + 27, cy - 18), (cx + 27, cy - 8), (cx + 4, cy - 19)],
                      fill="white")
        img = img.resize((THUMB_W, THUMB_H), Image.LANCZOS)
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        img.save(dest, "PNG")
        return str(dest)
    except Exception:
        return None


def media_duration(path):
    """ffmpeg 출력에서 길이(초)를 읽습니다. 실패하면 None."""
    try:
        p = subprocess.run([ffmpeg_exe(), "-nostdin", "-i", path], capture_output=True,
                           creationflags=NO_WINDOW, timeout=20)
        m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr.decode("utf-8", "replace"))
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- 화면 부품
class FlatButton(tk.Label):
    """색을 자유롭게 줄 수 있는 납작한 버튼."""

    def __init__(self, parent, text, command, bg, fg, hover, font, padx=16, pady=8, **kw):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=font, padx=padx, pady=pady,
                         cursor="hand2", **kw)
        self._bg, self._hover, self.command = bg, hover, command
        self.bind("<Enter>", lambda e: self.configure(bg=self._hover))
        self.bind("<Leave>", lambda e: self.configure(bg=self._bg))
        self.bind("<Button-1>", lambda e: self.command())

    def set_colors(self, bg, fg, hover):
        self._bg, self._hover = bg, hover
        self.configure(bg=bg, fg=fg)


class IconButton(tk.Canvas):
    """줄 오른쪽의 작은 아이콘 버튼 (폴더, 더보기 ⋮). 줄에 마우스를 올렸을 때만 보입니다."""

    SIZE = 30

    def __init__(self, parent, kind, command, tip=""):
        super().__init__(parent, width=self.SIZE, height=self.SIZE, bg=CARD, highlightthickness=0,
                         bd=0, cursor="hand2")
        self.kind, self.command = kind, command
        self.row_bg, self.shown, self.hot = CARD, False, False
        self.bind("<Enter>", lambda e: self._hot(True))
        self.bind("<Leave>", lambda e: self._hot(False))
        self.bind("<Button-1>", lambda e: self.command(e))
        self.draw()

    def _hot(self, on):
        self.hot = on
        self.draw()

    def set_state(self, row_bg, shown):
        self.row_bg, self.shown = row_bg, shown
        self.draw()

    def draw(self):
        self.delete("all")
        bg = self.row_bg
        if self.hot:
            bg = "#E2E6FA"
        self.configure(bg=bg)
        if not (self.shown or self.hot):
            return
        c = ACCENT if self.hot else SUB
        if self.kind == "play":
            # 동그라미 안 재생 삼각형 (재생 + 코드 보기)
            self.create_oval(5, 5, 25, 25, outline=c, width=1.6)
            self.create_polygon(12, 10, 12, 20, 20.5, 15, fill=c, outline=c)
        elif self.kind == "folder":
            # 폴더 모양
            self.create_polygon(7, 10, 13, 10, 15, 12, 23, 12, 23, 22, 7, 22,
                                outline=c, fill="", width=1.6, joinstyle="round")
            self.create_line(7, 14, 23, 14, fill=c, width=1.2)
        else:
            for y in (9, 15, 21):
                self.create_oval(13.5, y - 1.8, 16.5, y + 1.8, fill=c, outline=c)


class Row(tk.Frame):
    def __init__(self, app, parent, item):
        super().__init__(parent, bg=CARD)
        self.app, self.item_id = app, item["id"]
        self.photo = None
        inner = tk.Frame(self, bg=CARD, padx=14, pady=9)
        inner.pack(fill="x")

        self.blank = tk.PhotoImage(width=THUMB_W, height=THUMB_H)
        self.thumb = tk.Label(inner, image=self.blank, bg="#D9DCE6", bd=0)
        self.thumb.pack(side="left")

        self.right = tk.Frame(inner, bg=CARD)
        self.right.pack(side="right", padx=(10, 0))
        self.more_btn = IconButton(self.right, "more", lambda e: app.show_menu(e, self.item_id, below=self.more_btn))
        self.more_btn.pack(side="right")
        self.folder_btn = IconButton(self.right, "folder", lambda e: app.reveal_item(self.item_id))
        self.folder_btn.pack(side="right", padx=(0, 2))
        self.play_btn = IconButton(self.right, "play", lambda e: app.open_player(self.item_id))
        self.play_btn.pack(side="right", padx=(0, 2))
        self.bar = ttk.Progressbar(self.right, length=150, maximum=100, style="Row.Horizontal.TProgressbar")
        self.hovered = False

        text = tk.Frame(inner, bg=CARD)
        text.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.title = tk.Label(text, bg=CARD, fg=TEXT, font=app.f_title, anchor="w", justify="left")
        self.title.pack(fill="x")
        self.meta = tk.Label(text, bg=CARD, fg=SUB, font=app.f_small, anchor="w", justify="left")
        self.meta.pack(fill="x", pady=(3, 0))
        self.chordline = tk.Label(text, bg=CARD, fg=SUB, font=app.f_small, anchor="w", justify="left")
        self.chordline.pack(fill="x", pady=(2, 0))

        tk.Frame(self, bg=LINE, height=1).pack(fill="x", padx=14)

        self.widgets = [self, inner, text, self.title, self.meta, self.chordline, self.right]
        for w in self.widgets + [self.thumb]:
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
            w.bind("<Button-1>", lambda e: app.select(self.item_id))
            w.bind("<Double-Button-1>", lambda e: app.open_item(self.item_id))
            w.bind("<Button-3>", lambda e: (app.select(self.item_id), app.show_menu(e, self.item_id)))
        for b in (self.play_btn, self.folder_btn, self.more_btn):
            b.bind("<Enter>", self._enter, add="+")
            b.bind("<Leave>", self._leave, add="+")
        self.refresh(item)

    def paint(self):
        selected = self.app.selected == self.item_id
        color = SELECTED if selected else (HOVER if self.hovered else CARD)
        for w in self.widgets:
            w.configure(bg=color)
        it = self.app.find(self.item_id) or {}
        show = self.hovered or selected
        self.folder_btn.set_state(color, show and it.get("status") == "done")
        self.play_btn.set_state(color, show and it.get("status") == "done")
        self.more_btn.set_state(color, show)

    def _set_bg(self, _color):
        self.hovered = _color == HOVER
        self.paint()

    def _enter(self, _):
        self._set_bg(HOVER)

    def _leave(self, _):
        # 줄 안의 다른 부품으로 옮겨 간 경우는 그대로 둠
        x, y = self.winfo_pointerxy()
        w = self.winfo_containing(x, y)
        while w is not None:
            if w is self:
                return
            w = w.master
        self._set_bg(CARD)

    def refresh(self, item):
        title = item.get("title") or item["url"]
        if len(title) > 110:
            title = title[:108] + "…"
        self.title.configure(text=title)

        st = item.get("status")
        if st == "done":
            parts = [fmt_duration(item.get("duration")), fmt_size(item.get("size")),
                     item.get("ext"), item.get("quality"), item.get("channel")]
            if item.get("file") and not os.path.exists(item["file"]):
                parts.append("파일 없음 (옮겨졌거나 삭제됨)")
            self.meta.configure(text="  ·  ".join(p for p in parts if p), fg=SUB)
            self.bar.pack_forget()
            cs = item.get("chords_status")
            if cs == "done":
                bits = ["♫ 코드 분석 완료"]
                if item.get("chords_key"):
                    bits.append(f"키 {item['chords_key']}")
                if item.get("chords_bpm"):
                    bits.append(f"{float(item['chords_bpm']):.0f} BPM")
                if item.get("chords_engine") == "classic":
                    bits.append("간단 분석")
                self.chordline.configure(text="  ·  ".join(bits) + "   (두 번 클릭: 재생 + 코드 보기)", fg=OK)
            elif cs in ("queued", "running"):
                self.chordline.configure(text=f"♫ {item.get('chords_note') or '코드 분석 중'}...", fg=ACCENT)
            elif cs == "error":
                self.chordline.configure(text="♫ 코드 분석 실패 (오른쪽 클릭: 다시 분석)", fg=DANGER)
            else:
                self.chordline.configure(text="♫ 코드 분석 전 (두 번 클릭하면 분석하고 재생)", fg=SUB)
        elif st == "error":
            self.meta.configure(text=f"실패: {item.get('error', '')}   (두 번 클릭: 자세히 / 오른쪽 클릭: 다시 받기)",
                                fg=DANGER)
            self.bar.pack_forget()
            self.chordline.configure(text="")
        else:
            kind = "MP3" if item["kind"] == "audio" else "MP4 " + (item.get("res_label") or BEST)
            note = item.get("note") or "대기 중"
            parts = [fmt_duration(item.get("duration")), kind, item.get("channel"), note]
            self.meta.configure(text="  ·  ".join(p for p in parts if p), fg=ACCENT)
            self.chordline.configure(text="")
            if st == "downloading":
                self.bar.pack(side="right")
                self.bar["value"] = item.get("progress", 0)
            else:
                self.bar.pack_forget()

        thumb = item.get("thumb")
        if thumb and self.photo is None and ImageTk and os.path.exists(thumb):
            try:
                self.photo = ImageTk.PhotoImage(Image.open(thumb))
                self.thumb.configure(image=self.photo)
            except Exception:
                pass
        self.paint()


# ---------------------------------------------------------------- 메인 화면
class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.settings = self.load_settings()
        self.items = self.load_history()
        self.rows = {}
        self.selected = None
        self.filter = "all"
        self.downloader = Downloader(self.events)
        self.analyzer = Analyzer(self.events)
        self.player = AudioPlayer()
        self.toast_job = None
        self.wheel_target = None

        self.setup_fonts()
        self.setup_style()
        root.title(APP_NAME)
        root.configure(bg=BG)
        root.geometry("1040x700")
        root.minsize(800, 560)

        self.build_footer()
        self.list_page = tk.Frame(root, bg=BG)
        self.list_page.pack(fill="both", expand=True)
        self.build_header()
        self.build_tabs()
        self.build_list()
        self.render_list()
        self.player_view = PlayerView(self, root)

        for seq in ("<Control-v>", "<Control-V>"):
            root.bind(seq, lambda e: self.paste_link())
        root.bind("<Delete>", lambda e: (not self.player_view.shown) and self.selected
                  and self.delete_item(self.selected))
        root.bind("<Return>", lambda e: (not self.player_view.shown) and self.selected
                  and self.open_item(self.selected))
        root.bind("<space>", lambda e: self.player_view.on_key("space", e))
        root.bind("<Left>", lambda e: self.player_view.on_key("left", e))
        root.bind("<Right>", lambda e: self.player_view.on_key("right", e))
        root.bind("<Escape>", lambda e: self.player_view.on_key("escape", e))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll)

    # ---------- 설정/기록 ----------
    def load_settings(self):
        st = read_json(SETTINGS_FILE, None)
        if not isinstance(st, dict):  # 예전 버전 설정 가져오기
            st = read_json(APP_DIR / "settings.json", {})
            if not isinstance(st, dict):
                st = {}
        st.setdefault("folder", str(Path.home() / "Downloads"))
        st.setdefault("kind", "audio")
        st.setdefault("res", BEST)
        st.setdefault("mp3_quality", "320")
        if st["res"] not in RES_CHOICES:
            st["res"] = BEST
        if st["kind"] not in ("audio", "video"):
            st["kind"] = "audio"
        return st

    def save_settings(self):
        write_json(SETTINGS_FILE, self.settings)

    def load_history(self):
        items = read_json(HISTORY_FILE, None)
        if items is None and OLD_HISTORY.exists():  # 처음 켤 때 튜브담기 기록 가져오기
            items = read_json(OLD_HISTORY, [])
        if not isinstance(items, list):
            return []
        for it in items:
            if it.get("status") not in ("done", "error"):
                it.update(status="error", error="프로그램이 꺼져서 중단됐습니다.")
            if it.get("chords_status") in ("queued", "running"):
                it["chords_status"] = None
            if it.get("chords_status") == "done" and not chord_file(it["id"]).exists():
                it["chords_status"] = None
        return items

    def save_history(self):
        keep = [i for i in self.items if i.get("status") in ("done", "error")]
        write_json(HISTORY_FILE, keep)

    def find(self, item_id):
        return next((i for i in self.items if i["id"] == item_id), None)

    # ---------- 모양 ----------
    def setup_fonts(self):
        fams = set(tkfont.families(self.root))
        family = next((f for f in ("Malgun Gothic", "맑은 고딕", "Apple SD Gothic Neo",
                                    "NanumGothic", "Noto Sans CJK KR") if f in fams), "TkDefaultFont")
        self.f_base = (family, 10)
        self.f_small = (family, 9)
        self.f_title = (family, 11)
        self.f_bold = (family, 10, "bold")
        self.f_tab = (family, 11)
        self.f_tab_on = (family, 11, "bold")
        self.f_big = (family, 12, "bold")
        self.root.option_add("*Font", self.f_base)

    def setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Row.Horizontal.TProgressbar", troughcolor=ACCENT_SOFT, background=ACCENT,
                        bordercolor=ACCENT_SOFT, lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
        style.configure("TCombobox", padding=4)
        style.configure("Vertical.TScrollbar", troughcolor=CARD, background="#CDD1DC",
                        bordercolor=CARD, arrowcolor=SUB, lightcolor="#CDD1DC", darkcolor="#CDD1DC")

    def build_header(self):
        head = tk.Frame(self.list_page, bg=CARD, padx=18, pady=14)
        head.pack(fill="x")
        tk.Frame(self.list_page, bg=LINE, height=1).pack(fill="x")

        self.paste_btn = FlatButton(head, "＋  링크 붙여넣기", self.paste_link, ACCENT, "white",
                                    ACCENT_DARK, self.f_big, padx=22, pady=10)
        self.paste_btn.pack(side="left")

        # 형식 선택 (오디오 / 영상)
        seg = tk.Frame(head, bg=LINE, padx=1, pady=1)
        seg.pack(side="left", padx=(18, 0))
        self.seg_audio = FlatButton(seg, "♪  오디오 MP3", lambda: self.set_kind("audio"),
                                    CARD, TEXT, HOVER, self.f_base, padx=12, pady=7)
        self.seg_video = FlatButton(seg, "▶  영상 MP4", lambda: self.set_kind("video"),
                                    CARD, TEXT, HOVER, self.f_base, padx=12, pady=7)
        self.seg_audio.pack(side="left")
        self.seg_video.pack(side="left", padx=(1, 0))

        self.res_var = tk.StringVar(value=self.settings["res"])
        self.res_box = ttk.Combobox(head, textvariable=self.res_var, values=RES_CHOICES,
                                    state="readonly", width=11)
        self.res_box.bind("<<ComboboxSelected>>", lambda e: self.on_res())
        self.res_box.pack(side="left", padx=(10, 0))

        FlatButton(head, "⚙  설정", self.open_settings, CARD, SUB, HOVER, self.f_base,
                   padx=10, pady=7).pack(side="right")
        FlatButton(head, "📂  내 파일 넣기", self.add_files, CARD, ACCENT, HOVER, self.f_base,
                   padx=10, pady=7).pack(side="right", padx=(0, 6))
        tk.Label(head, text="주소를 복사한 뒤 누르거나 Ctrl+V", bg=CARD, fg=SUB,
                 font=self.f_small).pack(side="left", padx=(16, 0))
        self.set_kind(self.settings["kind"], save=False)

    def build_footer(self):
        foot = tk.Frame(self.root, bg=CARD, padx=18, pady=9)
        foot.pack(fill="x", side="bottom")
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x", side="bottom")
        self.folder_var = tk.StringVar()
        tk.Label(foot, text="저장 폴더", bg=CARD, fg=SUB, font=self.f_small).pack(side="left")
        tk.Label(foot, textvariable=self.folder_var, bg=CARD, fg=TEXT, font=self.f_small).pack(
            side="left", padx=(8, 0))
        FlatButton(foot, "폴더 열기", self.open_folder, CARD, ACCENT, HOVER, self.f_small,
                   padx=8, pady=2).pack(side="left", padx=(8, 0))
        self.toast = tk.Label(foot, text="", bg=CARD, fg=SUB, font=self.f_small)
        self.toast.pack(side="right")
        self.now_playing = FlatButton(foot, "", lambda: self.player_view.item_id
                                      and self.open_player(self.player_view.item_id),
                                      ACCENT_SOFT, ACCENT, "#DDE2FB", self.f_small, padx=10, pady=2)
        self.update_folder_label()

    def build_tabs(self):
        bar = tk.Frame(self.list_page, bg=BG, padx=18)
        bar.pack(fill="x", pady=(10, 0))
        self.tabs = {}
        for key, label in (("all", "전체"), ("video", "동영상"), ("audio", "오디오")):
            box = tk.Frame(bar, bg=BG)
            box.pack(side="left", padx=(0, 20))
            lb = tk.Label(box, text=label, bg=BG, fg=SUB, font=self.f_tab, cursor="hand2", pady=4)
            lb.pack()
            line = tk.Frame(box, bg=BG, height=3)
            line.pack(fill="x")
            lb.bind("<Button-1>", lambda e, k=key: self.set_filter(k))
            self.tabs[key] = (lb, line)
        self.count_var = tk.StringVar()
        tk.Label(bar, textvariable=self.count_var, bg=BG, fg=SUB, font=self.f_small).pack(side="right")
        self.update_tabs()

    def build_list(self):
        wrap = tk.Frame(self.list_page, bg=BG, padx=18, pady=8)
        wrap.pack(fill="both", expand=True)
        card = tk.Frame(wrap, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(card, bg=CARD, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(card, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list_frame = tk.Frame(self.canvas, bg=CARD)
        self.list_win = self.canvas.create_window(0, 0, window=self.list_frame, anchor="nw")
        self.list_frame.bind("<Configure>",
                             lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.list_win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.set_wheel(self.canvas, self.list_frame))
        self.canvas.bind("<Leave>", lambda e: self.set_wheel(None))
        self.empty = tk.Label(card, bg=CARD, fg=SUB, font=self.f_title, justify="center",
                              text="아직 받은 곡이 없습니다.\n\n유튜브에서 주소를 복사하고\n"
                                   "위의 [링크 붙여넣기] 를 누르세요.\n\n"
                                   "컴퓨터에 있는 음악은 [내 파일 넣기] 로 넣을 수 있어요.")

    def set_wheel(self, canvas, inner=None):
        """마우스 휠로 스크롤할 목록 (마우스가 올라간 곳)."""
        self.wheel_target = (canvas, inner) if canvas else None
        if canvas:
            self.root.bind_all("<MouseWheel>", self._wheel)
            self.root.bind_all("<Button-4>", lambda e: self._scroll(-3))
            self.root.bind_all("<Button-5>", lambda e: self._scroll(3))
        else:
            for s in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.root.unbind_all(s)

    def _scroll(self, n):
        if not self.wheel_target:
            return
        canvas, inner = self.wheel_target
        if inner.winfo_height() > canvas.winfo_height():
            canvas.yview_scroll(n, "units")

    def _wheel(self, e):
        self._scroll(int(-e.delta / 120) * 3 or (-1 if e.delta > 0 else 1))

    # ---------- 화면 갱신 ----------
    def set_kind(self, kind, save=True):
        self.settings["kind"] = kind
        on = (ACCENT_SOFT, ACCENT, ACCENT_SOFT)
        off = (CARD, SUB, HOVER)
        self.seg_audio.set_colors(*(on if kind == "audio" else off))
        self.seg_video.set_colors(*(on if kind == "video" else off))
        self.res_box.configure(state="readonly" if kind == "video" else "disabled")
        if save:
            self.save_settings()

    def on_res(self):
        self.settings["res"] = self.res_var.get()
        self.save_settings()

    def set_filter(self, key):
        self.filter = key
        self.update_tabs()
        self.render_list()

    def update_tabs(self):
        for key, (lb, line) in self.tabs.items():
            active = key == self.filter
            lb.configure(fg=TEXT if active else SUB, font=self.f_tab_on if active else self.f_tab)
            line.configure(bg=ACCENT if active else BG)

    def visible_items(self):
        if self.filter == "all":
            return list(self.items)
        return [i for i in self.items if i["kind"] == self.filter]

    def render_list(self):
        for r in self.rows.values():
            r.destroy()
        self.rows.clear()
        items = self.visible_items()
        if self.selected not in {i["id"] for i in items}:
            self.selected = None
        for it in reversed(items):  # 최근 것이 위로
            row = Row(self, self.list_frame, it)
            row.pack(fill="x")
            self.rows[it["id"]] = row
        self.count_var.set(f"{len(items)}개 항목")
        if items:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.42, anchor="center")
        self.canvas.yview_moveto(0)

    def update_folder_label(self):
        f = self.settings["folder"]
        self.folder_var.set(f if len(f) < 70 else "…" + f[-68:])

    def show_toast(self, text, color=SUB, ms=4000):
        self.toast.configure(text=text, fg=color)
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(ms, lambda: self.toast.configure(text=""))

    # ---------- 동작 ----------
    def paste_link(self):
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            text = ""
        if not looks_like_url(text):
            self.show_toast("클립보드에 유튜브 주소가 없습니다. 주소를 먼저 복사해 주세요.", DANGER)
            return
        if not text.startswith("http"):
            text = "https://" + text
        self.start(text, self.settings["kind"], self.settings["res"])

    def start(self, url, kind, res_label):
        for it in self.items:
            if it["url"] == url and it["kind"] == kind and it["status"] in ("queued", "downloading"):
                self.show_toast("이미 받는 중인 주소입니다.")
                return
        height = None
        if kind == "video" and res_label != BEST:
            height = int(res_label.split("p")[0])
        item = {"id": f"{int(time.time() * 1000)}_{next(_ids)}", "url": url, "kind": kind,
                "height": height, "res_label": res_label if kind == "video" else "",
                "title": url, "status": "queued", "created": time.time()}
        self.items.append(item)
        if self.filter not in ("all", kind):
            self.set_filter("all")
        else:
            self.render_list()
        self.downloader.add(item, self.settings)
        self.show_toast("목록에 추가했습니다.", OK)

    def open_item(self, item_id):
        it = self.find(item_id)
        if not it:
            return
        if it["status"] == "error":
            messagebox.showerror(APP_NAME, f"{it.get('error', '')}\n\n{it.get('detail', '')}".strip())
        elif it["status"] == "done":
            self.open_player(item_id)

    def open_external(self, item_id):
        it = self.find(item_id)
        if it and it.get("file") and os.path.exists(it["file"]):
            open_path(it["file"])
        else:
            self.show_toast("파일을 찾을 수 없습니다. 옮겨졌거나 삭제된 것 같아요.", DANGER)

    def open_player(self, item_id):
        it = self.find(item_id)
        if not it or it.get("status") != "done":
            return
        if not (it.get("file") and os.path.exists(it["file"])):
            self.show_toast("파일을 찾을 수 없습니다. 옮겨졌거나 삭제된 것 같아요.", DANGER)
            return
        if np is None:
            messagebox.showerror(APP_NAME, "재생에 필요한 프로그램(numpy)이 없습니다.\n"
                                           "'코드담기 실행.bat' 으로 다시 켜 주세요.")
            return
        if it.get("chords_status") not in ("done", "queued", "running"):
            self.analyze(item_id, first=True)
        elif it.get("chords_status") == "queued":
            self.analyzer.add(item_id, it["file"], first=True)  # 지금 볼 곡을 먼저
        self.select(item_id)
        self.player_view.open(it)

    def show_list(self):
        # 목록 화면에서는 노래가 나오지 않게: 돌아올 때 멈춥니다 (위치는 기억).
        if self.player.playing:
            self.player.pause()
            self.player_view.update_play_btn()
        self.player_view.hide()
        self.list_page.pack(fill="both", expand=True)
        self.update_now_playing()
        rows = self.rows.get(self.player_view.item_id or "")
        if rows:
            rows.refresh(self.find(self.player_view.item_id) or {})

    def update_now_playing(self):
        pv = self.player_view
        if pv.item and not pv.shown and self.player.playing:
            self.now_playing.configure(text=f"♫ 재생 중: {(pv.item.get('title') or '')[:30]}  ·  코드 화면으로")
            self.now_playing.pack(side="right", padx=(0, 12))
        else:
            self.now_playing.pack_forget()

    def analyze(self, item_id, first=False):
        it = self.find(item_id)
        if not it or it.get("status") != "done" or not it.get("file"):
            return
        if not os.path.exists(it["file"]):
            self.show_toast("파일을 찾을 수 없어 분석할 수 없습니다.", DANGER)
            return
        try:
            chord_file(item_id).unlink()
        except OSError:
            pass
        it.update(chords_status="queued", chords_note="분석 대기 중")
        if item_id in self.rows:
            self.rows[item_id].refresh(it)
        self.analyzer.add(item_id, it["file"], first=first)

    def add_files(self):
        paths = filedialog.askopenfilenames(parent=self.root, title="코드를 볼 음악/영상 파일 고르기",
                                            filetypes=MEDIA_TYPES,
                                            initialdir=self.settings.get("folder") or str(Path.home()))
        added = 0
        for path in paths:
            path = os.path.normpath(path)
            if any(i.get("file") == path for i in self.items):
                continue
            ext = os.path.splitext(path)[1].lower()
            is_video = ext in VIDEO_EXT
            iid = f"{int(time.time() * 1000)}_{next(_ids)}"
            item = {"id": iid, "url": "", "local": True, "kind": "video" if is_video else "audio",
                    "title": os.path.splitext(os.path.basename(path))[0], "status": "done",
                    "file": path, "size": os.path.getsize(path), "ext": ext[1:].upper(),
                    "channel": "내 파일", "created": time.time(), "finished": time.time(),
                    "duration": media_duration(path),
                    "thumb": make_local_thumb(THUMB_DIR / f"{iid}.png", path, is_video)}
            self.items.append(item)
            added += 1
            self.analyzer.add(iid, path)
            item.update(chords_status="queued", chords_note="분석 대기 중")
        if added:
            self.save_history()
            if self.filter != "all":
                self.set_filter("all")
            else:
                self.render_list()
            self.show_toast(f"{added}곡을 넣었습니다. 코드 분석을 시작합니다.", OK)
        elif paths:
            self.show_toast("이미 목록에 있는 파일입니다.")

    def select(self, item_id):
        old, self.selected = self.selected, item_id
        for i in (old, item_id):
            if i in self.rows:
                self.rows[i].paint()

    def show_menu(self, event, item_id, below=None):
        it = self.find(item_id)
        if not it:
            return
        self.select(item_id)
        m = tk.Menu(self.root, tearoff=0, font=self.f_base, bg=CARD, fg=TEXT,
                    activebackground=ACCENT_SOFT, activeforeground=TEXT, relief="flat", bd=1)
        has_file = bool(it["status"] == "done" and it.get("file") and os.path.exists(it["file"]))
        finished = it["status"] in ("done", "error")
        on = lambda ok: "normal" if ok else "disabled"
        has_url = bool(it.get("url"))
        busy = it.get("chords_status") in ("queued", "running")
        m.add_command(label="재생 + 코드 보기", accelerator="Enter",
                      command=lambda: self.open_player(item_id), state=on(has_file))
        m.add_command(label="다른 프로그램으로 열기", command=lambda: self.open_external(item_id),
                      state=on(has_file))
        m.add_command(label="코드 다시 분석", command=lambda: self.analyze(item_id),
                      state=on(has_file and not busy))
        if it.get("chords_status") == "error":
            m.add_command(label="분석 오류 자세히 보기", command=lambda: self.show_analysis_error(item_id))
        m.add_command(label="폴더에서 보기", command=lambda: self.reveal_item(item_id),
                      state=on(it["status"] == "done"))
        m.add_separator()
        m.add_command(label="링크 주소 복사", command=lambda: self.copy_url(it), state=on(has_url))
        m.add_command(label="브라우저에서 링크 열기", command=lambda: self.open_link(it), state=on(has_url))
        m.add_separator()
        m.add_command(label="링크 붙여넣기", accelerator="Ctrl+V", command=self.paste_link)
        m.add_command(label="다시 받기", command=lambda: self.retry(item_id), state=on(finished and has_url))
        if it["status"] == "error":
            m.add_command(label="오류 자세히 보기", command=lambda: self.open_item(item_id))
        m.add_separator()
        m.add_command(label="삭제...", accelerator="Del", command=lambda: self.delete_item(item_id),
                      state=on(finished))
        m.add_command(label="모두 삭제...", command=self.delete_all, state=on(bool(self.items)))
        if below is not None:  # ⋮ 버튼 바로 아래에 펼치기
            x, y = below.winfo_rootx() + below.winfo_width() - 220, below.winfo_rooty() + below.winfo_height()
        else:
            x, y = event.x_root, event.y_root
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def reveal_item(self, item_id):
        it = self.find(item_id)
        if not it or it.get("status") != "done":
            return
        f = it.get("file")
        if f and os.path.exists(f):
            reveal(f)
        else:
            folder = os.path.dirname(f) if f else self.settings["folder"]
            self.show_toast("파일이 옮겨졌거나 삭제되어 폴더만 엽니다.", DANGER)
            if os.path.isdir(folder):
                open_path(folder)

    def show_analysis_error(self, item_id):
        it = self.find(item_id) or {}
        messagebox.showerror(APP_NAME, "코드 분석에 실패했습니다.\n\n" + (it.get("chords_error") or "")[-600:])

    def open_link(self, it):
        import webbrowser

        webbrowser.open(it.get("webpage") or it["url"])

    def delete_item(self, item_id):
        it = self.find(item_id)
        if not it or it["status"] not in ("done", "error"):
            return
        has_file = bool(it.get("file") and os.path.exists(it["file"]))
        title = (it.get("title") or it["url"])[:60]
        if has_file:
            ans = messagebox.askyesnocancel(
                APP_NAME, f"'{title}' 을(를) 삭제할까요?\n\n"
                          "예: 받은 파일도 함께 삭제\n아니요: 목록에서만 지우기 (파일은 남김)\n취소: 그만두기")
            if ans is None:
                return
            if ans:
                try:
                    os.remove(it["file"])
                except OSError:
                    self.show_toast("파일을 지우지 못했습니다. 다른 프로그램에서 열려 있는지 확인해 주세요.", DANGER)
                    return
        self.remove(item_id)

    def delete_all(self):
        busy = [i for i in self.items if i["status"] in ("queued", "downloading")]
        if not messagebox.askyesno(APP_NAME, "목록을 모두 지울까요?\n받은 파일은 지워지지 않고 그대로 남습니다."):
            return
        if self.player_view.item_id and self.player_view.item_id not in {i["id"] for i in busy}:
            self.show_list()
            self.player_view.close_song()
        for it in self.items:
            if it in busy:
                continue
            for f in (it.get("thumb"), chord_file(it["id"])):
                if f and not str(f).startswith(str(OLD_HISTORY.parent)):
                    try:
                        os.remove(f)
                    except OSError:
                        pass
        self.items[:] = busy
        self.save_history()
        self.render_list()

    def copy_url(self, it):
        self.root.clipboard_clear()
        self.root.clipboard_append(it.get("webpage") or it["url"])
        self.show_toast("링크 주소를 복사했습니다.")

    def retry(self, item_id):
        it = self.find(item_id)
        if it:
            self.start(it.get("webpage") or it["url"], it["kind"], it.get("res_label") or BEST)

    def remove(self, item_id):
        it = self.find(item_id)
        if not it:
            return
        if self.player_view.item_id == item_id:
            self.show_list()
            self.player_view.close_song()
        self.items.remove(it)
        for f in (it.get("thumb"), chord_file(item_id)):
            if f and not str(f).startswith(str(OLD_HISTORY.parent)):  # 튜브담기 썸네일은 그대로
                try:
                    os.remove(f)
                except OSError:
                    pass
        self.save_history()
        self.render_list()

    def open_folder(self):
        f = self.settings["folder"]
        try:
            os.makedirs(f, exist_ok=True)
            open_path(f)
        except Exception:
            self.show_toast("폴더를 열 수 없습니다. 설정에서 저장 폴더를 확인해 주세요.", DANGER)

    def open_settings(self):
        SettingsDialog(self)

    def on_close(self):
        busy = any(i["status"] in ("queued", "downloading") for i in self.items)
        if busy and not messagebox.askyesno(APP_NAME, "아직 받는 중인 항목이 있습니다. 그래도 끌까요?"):
            return
        self.save_history()
        self.player.close()
        self.root.destroy()

    # ---------- 작업자 → 화면 ----------
    def poll(self):
        changed = False
        try:
            while True:
                kind, iid, fields = self.events.get_nowait()
                if kind == "call":
                    iid()
                    continue
                it = self.find(iid)
                if not it:
                    continue
                it.update(fields)
                row = self.rows.get(iid)
                if row:
                    row.refresh(it)
                if "chords_status" in fields or "chords_note" in fields:
                    self.player_view.on_item_update(it)
                if fields.get("chords_status") in ("done", "error"):
                    changed = True
                    if fields["chords_status"] == "error":
                        self.show_toast("코드 분석에 실패한 곡이 있습니다. 오른쪽 클릭으로 이유를 볼 수 있어요.",
                                        DANGER, 8000)
                if fields.get("status") == "done":
                    changed = True
                    self.show_toast(f"받기 완료: {(it.get('title') or '')[:40]}  ·  코드 분석을 시작합니다", OK, 6000)
                    if it.get("file") and os.path.exists(it["file"]):
                        self.analyzer.add(iid, it["file"])
                elif fields.get("status") == "error":
                    changed = True
                    self.show_toast("받지 못한 항목이 있습니다. 빨간 줄을 두 번 클릭하면 이유가 보여요.",
                                    DANGER, 8000)
        except queue.Empty:
            pass
        if changed:
            self.save_history()
        if self.now_playing.winfo_ismapped() and not self.player.playing:
            self.update_now_playing()
        self.root.after(100, self.poll)


# ---------------------------------------------------------------- 재생 + 코드 화면
class SeekBar(tk.Canvas):
    """재생 위치 막대. 누르거나 끌어서 옮깁니다."""

    def __init__(self, parent, on_seek, height=22):
        super().__init__(parent, height=height, bg=CARD, highlightthickness=0, bd=0, cursor="hand2")
        self.on_seek = on_seek
        self.frac = 0.0
        self.dragging = False
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)

    def _frac_at(self, x):
        w = max(self.winfo_width() - 16, 1)
        return min(max((x - 8) / w, 0.0), 1.0)

    def _press(self, e):
        self.dragging = True
        self.frac = self._frac_at(e.x)
        self.draw()

    def _drag(self, e):
        self.frac = self._frac_at(e.x)
        self.draw()

    def _release(self, e):
        self.dragging = False
        self.on_seek(self._frac_at(e.x))

    def set(self, frac):
        if not self.dragging:
            self.frac = min(max(frac, 0.0), 1.0)
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        y = h // 2
        x1 = 8 + (w - 16) * self.frac
        self.create_line(8, y, w - 8, y, fill=ACCENT_SOFT, width=6, capstyle="round")
        self.create_line(8, y, x1, y, fill=ACCENT, width=6, capstyle="round")
        self.create_oval(x1 - 7, y - 7, x1 + 7, y + 7, fill=CARD, outline=ACCENT, width=3)


class PlayerView:
    """곡을 재생하면서 지금 코드 / 다음 코드 / 코드 흐름 / 전체 코드표를 보여 줍니다."""

    PPS = 70           # 코드 흐름 막대: 1초당 픽셀
    COLS = 8           # 코드표 한 줄 칸 수

    def __init__(self, app, root):
        self.app, self.root = app, root
        self.player = app.player
        self.item_id = None
        self.item = None
        self.data = None            # 분석 결과 dict
        self.chords = []
        self.shift = 0              # 조옮김 (반음)
        self.cur = -2
        self.hl = -1               # 코드표에서 칠해 둔 칸
        self.cells = []
        self.shown = False
        self.loading = False
        self.load_token = 0
        self.tick_job = None
        self.ended_reported = False
        fam = app.f_base[0]
        self.f_now = (fam, 88, "bold")
        self.f_next = (fam, 40, "bold")
        self.f_cell = (fam, 15, "bold")
        self.f_cell_t = (fam, 8)
        self.f_lane = (fam, 13, "bold")
        self.f_head = (fam, 15, "bold")
        self.f_ctrl = (fam, 18)
        self.build()

    # ---------- 화면 만들기 ----------
    def build(self):
        a = self.app
        self.page = tk.Frame(self.root, bg=BG)

        head = tk.Frame(self.page, bg=CARD, padx=14, pady=10)
        head.pack(fill="x")
        tk.Frame(self.page, bg=LINE, height=1).pack(fill="x")
        FlatButton(head, "←  목록", self.back, CARD, ACCENT, HOVER, a.f_bold, padx=10, pady=6).pack(side="left")
        self.blank = tk.PhotoImage(width=THUMB_W, height=THUMB_H)
        self.thumb = tk.Label(head, image=self.blank, bg="#D9DCE6", bd=0)
        self.thumb.pack(side="left", padx=(10, 12))
        self.photo = None
        info = tk.Frame(head, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        self.title = tk.Label(info, bg=CARD, fg=TEXT, font=self.f_head, anchor="w")
        self.title.pack(fill="x")
        self.meta = tk.Label(info, bg=CARD, fg=SUB, font=a.f_small, anchor="w")
        self.meta.pack(fill="x", pady=(3, 0))
        self.video_btn = FlatButton(head, "▶  영상으로 보기", self.open_video, CARD, SUB, HOVER, a.f_small,
                                    padx=8, pady=4)
        self.reanalyze_btn = FlatButton(head, "↻  다시 분석", self.reanalyze, CARD, SUB, HOVER, a.f_small,
                                        padx=8, pady=4)
        self.reanalyze_btn.pack(side="right")

        # 아래쪽 재생 조작부 (먼저 붙여서 항상 보이게)
        ctrl = tk.Frame(self.page, bg=CARD, padx=16, pady=10)
        ctrl.pack(fill="x", side="bottom")
        tk.Frame(self.page, bg=LINE, height=1).pack(fill="x", side="bottom")
        row1 = tk.Frame(ctrl, bg=CARD)
        row1.pack(fill="x")
        self.t_now = tk.Label(row1, text="0:00", bg=CARD, fg=TEXT, font=a.f_small, width=6, anchor="w")
        self.t_now.pack(side="left")
        self.t_total = tk.Label(row1, text="0:00", bg=CARD, fg=SUB, font=a.f_small, width=6, anchor="e")
        self.t_total.pack(side="right")
        self.seek = SeekBar(row1, self.seek_frac)
        self.seek.pack(side="left", fill="x", expand=True, padx=6)

        row2 = tk.Frame(ctrl, bg=CARD)
        row2.pack(fill="x", pady=(6, 0))
        mid = tk.Frame(row2, bg=CARD)
        mid.pack(side="left", expand=True)
        FlatButton(mid, "⏪ 5초", lambda: self.skip(-5), CARD, TEXT, HOVER, a.f_base, padx=10, pady=6).pack(side="left")
        self.play_btn = FlatButton(mid, "▶  재생", self.toggle, ACCENT, "white", ACCENT_DARK, a.f_big,
                                   padx=22, pady=8)
        self.play_btn.pack(side="left", padx=8)
        FlatButton(mid, "5초 ⏩", lambda: self.skip(5), CARD, TEXT, HOVER, a.f_base, padx=10, pady=6).pack(side="left")

        tr = tk.Frame(row2, bg=CARD)
        tr.place(relx=0.0, rely=0.5, anchor="w")
        tk.Label(tr, text="조옮김", bg=CARD, fg=SUB, font=a.f_small).pack(side="left")
        FlatButton(tr, "−", lambda: self.set_shift(self.shift - 1), ACCENT_SOFT, ACCENT, "#DDE2FB", a.f_bold,
                   padx=9, pady=2).pack(side="left", padx=(6, 0))
        self.shift_lb = tk.Label(tr, text="0", bg=CARD, fg=TEXT, font=a.f_bold, width=3)
        self.shift_lb.pack(side="left")
        FlatButton(tr, "+", lambda: self.set_shift(self.shift + 1), ACCENT_SOFT, ACCENT, "#DDE2FB", a.f_bold,
                   padx=9, pady=2).pack(side="left")

        vol = tk.Frame(row2, bg=CARD)
        vol.place(relx=1.0, rely=0.5, anchor="e")
        tk.Label(vol, text="음량", bg=CARD, fg=SUB, font=a.f_small).pack(side="left", padx=(0, 6))
        self.vol = SeekBar(vol, self.set_volume, height=18)
        self.vol.configure(width=120)
        self.vol.pack(side="left")
        self.vol.set(self.player.volume)
        self.vol.bind("<B1-Motion>", lambda e: (SeekBar._drag(self.vol, e),
                                                self.set_volume(self.vol.frac)), add="")

        # 가운데: 지금 / 다음 코드
        big = tk.Frame(self.page, bg=BG)
        big.pack(fill="x", padx=18, pady=(12, 0))
        now_card = tk.Frame(big, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        now_card.pack(side="left", fill="both", expand=True)
        tk.Label(now_card, text="지금", bg=CARD, fg=SUB, font=a.f_small, anchor="w", padx=14, pady=6).pack(fill="x")
        self.now = tk.Label(now_card, text="–", bg=CARD, fg=ACCENT, font=self.f_now, pady=0)
        self.now.pack(fill="x")
        self.now_bar = tk.Canvas(now_card, height=6, bg=CARD, highlightthickness=0)
        self.now_bar.pack(fill="x", padx=14, pady=(0, 12))
        next_card = tk.Frame(big, bg=CARD, highlightthickness=1, highlightbackground=LINE, width=300)
        next_card.pack(side="left", fill="y", padx=(12, 0))
        next_card.pack_propagate(False)
        tk.Label(next_card, text="다음", bg=CARD, fg=SUB, font=a.f_small, anchor="w", padx=14, pady=6).pack(fill="x")
        self.next = tk.Label(next_card, text="–", bg=CARD, fg=TEXT, font=self.f_next)
        self.next.pack(fill="both", expand=True)
        self.next_in = tk.Label(next_card, text="", bg=CARD, fg=SUB, font=a.f_small, pady=8)
        self.next_in.pack(fill="x")

        # 코드 흐름 (가로로 흘러가는 막대, 누르면 그 위치로)
        lane_card = tk.Frame(self.page, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        lane_card.pack(fill="x", padx=18, pady=(12, 0))
        self.lane = tk.Canvas(lane_card, height=64, bg=CARD, highlightthickness=0, cursor="hand2")
        self.lane.pack(fill="x")
        self.lane.bind("<Button-1>", self.lane_click)

        # 전체 코드표 (누르면 그 위치로)
        sheet_card = tk.Frame(self.page, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        sheet_card.pack(fill="both", expand=True, padx=18, pady=12)
        self.sheet = tk.Canvas(sheet_card, bg=CARD, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(sheet_card, orient="vertical", command=self.sheet.yview)
        self.sheet.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.sheet.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.sheet, bg=CARD, padx=8, pady=8)
        self.grid_win = self.sheet.create_window(0, 0, window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.sheet.configure(scrollregion=self.sheet.bbox("all")))
        self.sheet.bind("<Configure>", lambda e: self.sheet.itemconfigure(self.grid_win, width=e.width))
        self.sheet.bind("<Enter>", lambda e: self.app.set_wheel(self.sheet, self.grid))
        self.sheet.bind("<Leave>", lambda e: self.app.set_wheel(None))
        self.status = tk.Label(sheet_card, bg=CARD, fg=SUB, font=a.f_title, justify="center")

    # ---------- 열기/닫기 ----------
    def open(self, item):
        if self.item_id != item["id"]:
            self.close_song()
            self.item_id, self.item = item["id"], item
            self.shift = int(item.get("shift") or 0)
            self.shift_lb.configure(text=f"{self.shift:+d}" if self.shift else "0")
            self.fill_header()
            self.load_chords()
            self.load_audio()
        self.app.list_page.pack_forget()
        self.page.pack(fill="both", expand=True)
        self.shown = True
        self.page.focus_set()
        self.app.update_now_playing()
        self.schedule()

    def hide(self):
        self.shown = False
        self.page.pack_forget()

    def back(self):
        self.app.show_list()

    def close_song(self):
        self.player.unload()
        self.load_token += 1
        self.item_id = self.item = self.data = None
        self.chords = []
        self.cur = -2
        self.loading = False
        self.update_play_btn()

    def fill_header(self):
        it = self.item
        self.title.configure(text=(it.get("title") or "")[:90])
        self.photo = None
        thumb = it.get("thumb")
        if thumb and ImageTk and os.path.exists(thumb):
            try:
                self.photo = ImageTk.PhotoImage(Image.open(thumb))
            except Exception:
                self.photo = None
        self.thumb.configure(image=self.photo or self.blank)
        if it.get("kind") == "video":
            self.video_btn.pack(side="right", padx=(0, 6))
        else:
            self.video_btn.pack_forget()
        self.update_meta()

    def update_meta(self):
        it = self.item or {}
        parts = [it.get("channel")]
        d = self.data
        if d:
            if d.get("key"):
                k = transpose(d["key"], self.shift, d["key"])
                parts.append(f"키 {k}" + (f" (원래 {d['key']})" if self.shift else ""))
            if d.get("bpm"):
                parts.append(f"{d['bpm']:.0f} BPM")
            parts.append("BTC 모델 분석" if d.get("engine") == "btc" else "간단 분석 (BTC 모델 없음)")
        self.meta.configure(text="  ·  ".join(p for p in parts if p))

    def load_audio(self):
        self.loading = True
        token = self.load_token
        path = self.item["file"]
        self.t_total.configure(text=fmt_clock(self.item.get("duration")))
        self.update_play_btn()

        def work():
            try:
                data, err = decode_for_playback(path), None
            except Exception as e:
                data, err = None, str(e)
            # 화면은 주 스레드에서만 건드립니다 (poll 이 꺼내 실행)
            self.app.events.put(("call", lambda: self._audio_ready(token, data, err), None))

        threading.Thread(target=work, daemon=True).start()

    def _audio_ready(self, token, data, err):
        if token != self.load_token:
            return
        self.loading = False
        if data is None:
            messagebox.showerror(APP_NAME, "곡을 열지 못했습니다.\n\n" + (err or "")[-400:])
            self.update_play_btn()
            return
        self.player.load(data)
        self.t_total.configure(text=fmt_clock(self.player.duration))
        if self.player.silent:
            self.app.show_toast("소리 장치를 열지 못해 소리 없이 코드만 진행합니다.", DANGER, 8000)
        if self.shown:  # 그사이 목록으로 돌아갔으면 재생하지 않음
            self.player.play()
        self.update_play_btn()

    def load_chords(self):
        self.data = load_chords(self.item_id) if self.item.get("chords_status") == "done" else None
        self.chords = list(self.data["chords"]) if self.data else []
        self.cur = -2
        self.build_sheet()
        self.update_meta()
        self.show_status()

    def on_item_update(self, it):
        if it["id"] != self.item_id:
            return
        if it.get("chords_status") == "done" and not self.data:
            self.load_chords()
        elif it.get("chords_status") in ("queued", "running") and self.data:
            self.load_chords()  # 다시 분석 시작
        else:
            self.show_status()

    def show_status(self):
        it = self.item or {}
        cs = it.get("chords_status")
        if self.chords:
            self.status.place_forget()
            return
        if cs == "error":
            text = "코드 분석에 실패했습니다.\n위의 [다시 분석] 을 눌러 보세요.\n\n" + (it.get("chords_error") or "")[-200:]
        elif cs in ("queued", "running"):
            text = (f"♫ {it.get('chords_note') or '코드 분석 중'}...\n\n"
                    "노래는 먼저 들으셔도 됩니다. 끝나면 코드가 바로 나타나요.\n"
                    "(4분 곡 기준 30초~1분, 처음 한 번은 모델 파일을 받느라 조금 더 걸립니다)")
        elif self.data is not None and not self.chords:
            text = "코드를 찾지 못했습니다."
        else:
            text = "아직 분석하지 않은 곡입니다."
        self.status.configure(text=text, fg=DANGER if cs == "error" else SUB)
        self.status.place(relx=0.5, rely=0.45, anchor="center")

    def build_sheet(self):
        for c in self.cells:
            c.destroy()
        self.cells = []
        self.hl = -1
        for i, c in enumerate(self.chords):
            cell = tk.Label(self.grid, bg=CARD, fg=TEXT, font=self.f_cell, cursor="hand2",
                            text=show_chord(transpose(c["chord"], self.shift, self.key())),
                            width=7, pady=6, highlightthickness=1, highlightbackground=LINE)
            cell.grid(row=i // self.COLS, column=i % self.COLS, padx=3, pady=3, sticky="nsew")
            cell.bind("<Button-1>", lambda e, t=c["start"]: self.seek_to(t))
            cell.bind("<Enter>", lambda e: self.app.set_wheel(self.sheet, self.grid))
            self.cells.append(cell)
        for col in range(self.COLS):
            self.grid.grid_columnconfigure(col, weight=1, uniform="c")
        self.sheet.yview_moveto(0)

    def key(self):
        return (self.data or {}).get("key")

    # ---------- 조작 ----------
    def toggle(self):
        if self.loading or self.player.data is None:
            return
        if self.player.playing:
            self.player.pause()
        else:
            self.player.play()
        self.update_play_btn()

    def update_play_btn(self):
        if self.loading:
            self.play_btn.configure(text="불러오는 중…")
        elif self.player.playing:
            self.play_btn.configure(text="⏸  일시정지")
        else:
            self.play_btn.configure(text="▶  재생")

    def skip(self, sec):
        self.seek_to(self.player.time() + sec)

    def seek_to(self, t):
        self.player.seek(t)
        self.cur = -2
        self.refresh()

    def seek_frac(self, frac):
        if self.player.duration:
            self.seek_to(frac * self.player.duration)

    def set_volume(self, frac):
        self.player.volume = frac

    def set_shift(self, n):
        n = max(-11, min(11, n))
        self.shift = n
        if self.item is not None:
            self.item["shift"] = n
            self.app.save_history()
        self.shift_lb.configure(text=f"{n:+d}" if n else "0")
        for c, cell in zip(self.chords, self.cells):
            cell.configure(text=show_chord(transpose(c["chord"], n, self.key())))
        self.cur = -2
        self.update_meta()
        self.refresh()

    def open_video(self):
        if self.player.playing:
            self.toggle()
        self.app.open_external(self.item_id)

    def reanalyze(self):
        if self.item_id and self.item.get("chords_status") not in ("queued", "running"):
            self.app.analyze(self.item_id, first=True)
            self.load_chords()

    def lane_click(self, e):
        w = self.lane.winfo_width()
        t = self.player.time() + (e.x - w * 0.25) / self.PPS
        self.seek_to(t)

    def on_key(self, key, e):
        if not self.shown:
            return
        if isinstance(e.widget, (tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        if key == "space":
            self.toggle()
        elif key == "left":
            self.skip(-5)
        elif key == "right":
            self.skip(5)
        elif key == "escape":
            self.back()
        return "break"

    # ---------- 매 프레임 ----------
    def schedule(self):
        if self.tick_job is None:
            self.tick_job = self.root.after(30, self.tick)

    def tick(self):
        self.tick_job = None
        if not self.shown:
            return
        self.refresh()
        if not self.player.playing and self.play_btn.cget("text").startswith("⏸"):
            self.update_play_btn()  # 곡이 끝남
        self.schedule()

    def refresh(self):
        t = self.player.time()
        dur = self.player.duration or float(self.item.get("duration") or 0) if self.item else 0
        self.t_now.configure(text=fmt_clock(t))
        self.seek.set(t / dur if dur else 0)
        chords = self.chords
        i = chord_index(chords, t)
        if i != self.cur:
            if 0 <= self.hl < len(self.cells):
                self.cells[self.hl].configure(bg=CARD, fg=TEXT, highlightbackground=LINE)
            self.cur = self.hl = i
            now = chords[i]["chord"] if i >= 0 else None
            nxt = next((c for c in chords[i + 1:] if c["chord"] not in ("N", "X")), None) if chords else None
            self.now.configure(text=show_chord(transpose(now, self.shift, self.key())) if chords else "–")
            self.next.configure(text=show_chord(transpose(nxt["chord"], self.shift, self.key())) if nxt else "–")
            if 0 <= i < len(self.cells):
                cell = self.cells[i]
                cell.configure(bg=ACCENT, fg="white", highlightbackground=ACCENT)
                self.scroll_into_view(cell)
        # 지금 코드가 얼마나 남았는지
        self.now_bar.delete("all")
        nxt_t = None
        if chords:
            j = i + 1
            while j < len(chords) and chords[j]["chord"] in ("N", "X"):
                j += 1
            if j < len(chords):
                nxt_t = chords[j]["start"]
        if 0 <= i < len(chords):
            c = chords[i]
            span = max(c["end"] - c["start"], 0.01)
            frac = min(max((t - c["start"]) / span, 0), 1)
            w = self.now_bar.winfo_width()
            self.now_bar.create_rectangle(0, 0, w, 6, fill=ACCENT_SOFT, outline="")
            self.now_bar.create_rectangle(0, 0, w * frac, 6, fill=ACCENT, outline="")
        self.next_in.configure(text=f"{nxt_t - t:.1f}초 뒤" if nxt_t is not None and nxt_t > t else "")
        self.draw_lane(t)

    def scroll_into_view(self, cell):
        self.root.update_idletasks()
        total = self.grid.winfo_height()
        view = self.sheet.winfo_height()
        if total <= view:
            return
        y = cell.winfo_y()
        top, bottom = self.sheet.canvasy(0), self.sheet.canvasy(view)
        if y < top + 10 or y + cell.winfo_height() > bottom - 10:
            self.sheet.yview_moveto(max(0, (y - view * 0.3) / total))

    def draw_lane(self, t):
        cv = self.lane
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        x0 = w * 0.25
        t_left, t_right = t - x0 / self.PPS, t + (w - x0) / self.PPS
        if self.data:
            for b in self.data.get("beats") or []:
                if t_left <= b <= t_right:
                    x = x0 + (b - t) * self.PPS
                    cv.create_line(x, h - 8, x, h - 2, fill="#C9CEDD")
        for k, c in enumerate(self.chords):
            if c["end"] < t_left or c["start"] > t_right:
                continue
            xa = x0 + (c["start"] - t) * self.PPS
            xb = x0 + (c["end"] - t) * self.PPS
            active = k == self.cur
            blank = c["chord"] in ("N", "X")
            fill = ACCENT if active else ("#F1F2F6" if blank else (ACCENT_SOFT if k % 2 else "#DFE4FB"))
            cv.create_rectangle(xa + 1, 8, xb - 1, h - 12, fill=fill, outline="")
            label = show_chord(transpose(c["chord"], self.shift, self.key()))
            if xb - xa > 26:
                cx = max(xa + 8, min(x0 + 8, xb - 40)) if xa < x0 < xb else xa + 8
                cv.create_text(cx, (h - 4) // 2, text=label, anchor="w", font=self.f_lane,
                               fill="white" if active else TEXT)
        cv.create_line(x0, 2, x0, h - 2, fill=DANGER, width=2)


class SettingsDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg=CARD, padx=22, pady=18)
        self.app = app
        self.title("설정")
        self.resizable(False, False)
        self.transient(app.root)

        tk.Label(self, text="설정", bg=CARD, fg=TEXT, font=app.f_big).grid(
            row=0, column=0, sticky="w", columnspan=3, pady=(0, 12))
        tk.Label(self, text="저장 폴더", bg=CARD, fg=SUB).grid(row=1, column=0, sticky="w")
        self.folder = tk.StringVar(value=app.settings["folder"])
        ttk.Entry(self, textvariable=self.folder, width=46).grid(row=2, column=0, columnspan=2, sticky="we")
        FlatButton(self, "바꾸기", self.pick, ACCENT_SOFT, ACCENT, "#DDE2FB", app.f_base,
                   padx=12, pady=4).grid(row=2, column=2, padx=(8, 0))

        tk.Label(self, text="MP3 음질 (kbps)", bg=CARD, fg=SUB).grid(row=3, column=0, sticky="w", pady=(14, 0))
        self.q = tk.StringVar(value=app.settings.get("mp3_quality", "320"))
        ttk.Combobox(self, textvariable=self.q, values=MP3_QUALITIES, state="readonly", width=8).grid(
            row=4, column=0, sticky="w")

        tk.Label(self, text="받은 기록", bg=CARD, fg=SUB).grid(row=5, column=0, sticky="w", pady=(14, 0))
        FlatButton(self, "기록 모두 지우기 (파일은 그대로)", self.clear_history, CARD, DANGER, HOVER,
                   app.f_base, padx=0, pady=2).grid(row=6, column=0, sticky="w")

        btns = tk.Frame(self, bg=CARD)
        btns.grid(row=7, column=0, columnspan=3, sticky="e", pady=(20, 0))
        FlatButton(btns, "취소", self.destroy, CARD, SUB, HOVER, app.f_base, padx=14, pady=6).pack(side="left")
        FlatButton(btns, "저장", self.save, ACCENT, "white", ACCENT_DARK, app.f_bold,
                   padx=18, pady=6).pack(side="left", padx=(8, 0))
        self.update_idletasks()  # 메인 창 가운데에 띄우기
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_reqwidth()) // 2
        y = app.root.winfo_rooty() + 80
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.grab_set()

    def pick(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.folder.get() or str(Path.home()))
        if d:
            self.folder.set(os.path.normpath(d))

    def clear_history(self):
        self.app.delete_all()

    def save(self):
        folder = self.folder.get().strip()
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            messagebox.showerror(APP_NAME, "저장 폴더를 만들 수 없습니다. 다른 폴더를 골라 주세요.", parent=self)
            return
        self.app.settings.update(folder=folder, mp3_quality=self.q.get())
        self.app.save_settings()
        self.app.update_folder_label()
        self.destroy()


def main():
    if sys.platform == "win32":
        try:  # 고해상도 화면에서 글자가 흐릿하지 않게
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
