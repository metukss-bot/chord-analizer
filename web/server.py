"""코드담기 웹 - 아이폰(사파리)에서 쓰는 코드담기 (집 윈도우 PC 가 서버 역할).

PC 에서 '코드담기 웹 서버 실행.bat' 으로 켜 두면, 같은 와이파이(또는 Tailscale)로 연결된
아이폰 사파리에서 주소를 열어 유튜브 MP3/MP4 받기, 코드 분석, 코드 보며 재생, 아이폰에 저장을 할 수 있습니다.
다운로드와 분석은 PC 가 하고, 아이폰은 화면과 재생만 합니다.

사용: python server.py [--port 8765]
"""

import argparse
import hashlib
import hmac
import ipaddress
import itertools
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import yt_dlp
except Exception:  # 서버는 켜지고, 받기만 오류로 알려 줌
    yt_dlp = None

APP_NAME = "코드담기 웹"
HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home())
BASE_DIR = Path(os.environ.get("CHORDAPP_DATA") or LOCAL / "ChordDamgi")
DATA_DIR = BASE_DIR / "web"
CHORD_DIR = DATA_DIR / "chords"
PLAY_DIR = DATA_DIR / "play"  # 아이폰 재생용 소리 파일 (영상에서 뽑은 것)
MODEL_DIR = BASE_DIR / "models"  # 윈도우 앱과 같이 씀
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
DEFAULT_FOLDER = Path.home() / "Downloads" / "코드담기"
for cand in (HERE / "analyze_worker.py", HERE.parent / "windows" / "analyze_worker.py"):
    if cand.exists():
        WORKER = cand
        break
else:
    WORKER = HERE / "analyze_worker.py"

NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".wma", ".opus"}
# 아이폰 사파리가 그대로 재생할 수 있는 소리 형식
SAFARI_AUDIO = {".mp3", ".m4a", ".aac", ".wav"}
RES_CHOICES = [None, 2160, 1440, 1080, 720, 480, 360]
MAX_UPLOAD = 4 * 1024 ** 3
_ids = itertools.count()

mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("application/manifest+json", ".webmanifest")


# ---------------------------------------------------------------- 공통 함수
def log(*args):
    print(time.strftime("[%H:%M:%S]"), *args, flush=True)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, data):
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as e:
        log("저장 실패:", e)


def ffmpeg_exe():
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def deno_path():
    try:
        import deno

        return deno.find_deno_bin()
    except Exception:
        return None


def console_python():
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return sys.executable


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
    if not text or " " in text or "\n" in text:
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
        hint = "PC 의 인터넷 연결을 확인해 주세요."
    else:
        hint = "PC 에서 서버를 껐다가 .bat 으로 다시 켜면 최신 버전으로 업데이트됩니다."
    return hint, msg[:800]


def thumb_url(info):
    if info.get("extractor_key") == "Youtube" and info.get("id"):
        return f"https://i.ytimg.com/vi/{info['id']}/mqdefault.jpg"
    return info.get("thumbnail")


def media_duration(path):
    try:
        p = subprocess.run([ffmpeg_exe(), "-nostdin", "-i", str(path)], capture_output=True,
                           creationflags=NO_WINDOW, timeout=20)
        m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr.decode("utf-8", "replace"))
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:150] or "file"


def keep_awake():
    """서버가 켜져 있는 동안 PC 가 잠자기 모드로 들어가지 않게 합니다 (화면은 꺼져도 됨)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception:
        pass


def local_addresses():
    """(종류, IP) 목록. 집 와이파이용 IP 와 Tailscale(100.x) IP 를 찾습니다."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    tailnet = ipaddress.ip_network("100.64.0.0/10")
    out = []
    for ip in sorted(ips):
        a = ipaddress.ip_address(ip)
        if a.is_loopback or a.is_link_local:
            continue
        if a in tailnet:
            out.append(("tailscale", ip))
        elif a.is_private:
            out.append(("home", ip))
    out.sort(key=lambda x: (x[0] != "home", x[1]))
    return out


# ---------------------------------------------------------------- 목록 (곡) 상태
class Library:
    def __init__(self):
        self.lock = threading.RLock()
        self.items = []
        self.version = 0
        self.settings = self.load_settings()
        self.load()

    def load_settings(self):
        st = read_json(SETTINGS_FILE, {})
        if not isinstance(st, dict):
            st = {}
        st.setdefault("folder", str(DEFAULT_FOLDER))
        st.setdefault("mp3_quality", "320")
        if not re.fullmatch(r"\d{6}", str(st.get("code", ""))):
            st["code"] = f"{secrets.randbelow(10 ** 6):06d}"
        st.setdefault("secret", secrets.token_hex(16))
        write_json(SETTINGS_FILE, st)
        return st

    def load(self):
        items = read_json(HISTORY_FILE, [])
        if not isinstance(items, list):
            items = []
        for it in items:
            if it.get("status") not in ("done", "error"):
                it.update(status="error", error="서버가 꺼져서 중단됐습니다.", note="")
            if it.get("chords_status") in ("queued", "running"):
                it["chords_status"] = None
            if it.get("chords_status") == "done" and not chord_file(it["id"]).exists():
                it["chords_status"] = None
            if it.get("status") == "done" and not (it.get("file") and os.path.exists(it["file"])):
                it["missing"] = True
        self.items = items

    def save(self):
        with self.lock:
            keep = [dict(i) for i in self.items if i.get("status") in ("done", "error")]
        write_json(HISTORY_FILE, keep)

    def find(self, iid):
        with self.lock:
            return next((i for i in self.items if i["id"] == iid), None)

    def add(self, item):
        with self.lock:
            self.items.append(item)
            self.version += 1
        self.save()

    def update(self, iid, **fields):
        with self.lock:
            it = self.find(iid)
            if it is None:
                return
            it.update(fields)
            self.version += 1
            final = fields.get("status") in ("done", "error") or fields.get("chords_status") in (
                "done", "error") or "shift" in fields
        if final:
            self.save()

    def remove(self, iid):
        with self.lock:
            it = self.find(iid)
            if it:
                self.items.remove(it)
                self.version += 1
        self.save()
        return it

    def public(self):
        with self.lock:
            out = []
            for it in self.items:
                d = {k: v for k, v in it.items() if k not in ("file", "detail")}
                d["has_file"] = bool(it.get("file")) and not it.get("missing")
                out.append(d)
            return {"version": self.version, "items": out[::-1]}


def new_id():
    return f"{int(time.time() * 1000)}_{next(_ids)}"


def chord_file(iid):
    return CHORD_DIR / f"{iid}.json"


# ---------------------------------------------------------------- 다운로드 작업
class Downloader:
    """유튜브 받기를 한 번에 하나씩 처리합니다."""

    def __init__(self, lib, analyzer):
        self.lib = lib
        self.analyzer = analyzer
        self.jobs = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, iid):
        self.jobs.put(iid)

    def _run(self):
        while True:
            iid = self.jobs.get()
            it = self.lib.find(iid)
            if not it:
                continue
            try:
                self._download(dict(it))
            except Exception as e:
                hint, detail = friendly_error(e)
                log("받기 실패:", detail[:200])
                self.lib.update(iid, status="error", error=hint, detail=detail, note="")

    def _download(self, item):
        if yt_dlp is None:
            raise RuntimeError("yt-dlp 가 설치되지 않았습니다.")
        iid, kind = item["id"], item["kind"]
        st = self.lib.settings
        folder = st.get("folder") or str(DEFAULT_FOLDER)
        os.makedirs(folder, exist_ok=True)
        send = lambda **f: self.lib.update(iid, **f)
        send(status="downloading", progress=0, note="정보 확인 중...")

        def hook(d):
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes", 0)
                pct = done * 100 / total if total else 0
                send(progress=round(pct, 1), note=f"PC 로 받는 중 {pct:.0f}% · {fmt_size(done)}")
            elif d["status"] == "finished":
                send(progress=100, note="파일 정리 중...")

        def pp_hook(d):
            if d["status"] == "started":
                names = {"ExtractAudio": "MP3로 변환 중...", "Merger": "영상과 소리 합치는 중..."}
                if d.get("postprocessor") in names:
                    send(progress=100, note=names[d["postprocessor"]])

        opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "windowsfilenames": True,
                "noprogress": True, "outtmpl": os.path.join(folder, "%(title)s.%(ext)s"),
                "progress_hooks": [hook], "postprocessor_hooks": [pp_hook]}
        ff = ffmpeg_exe()
        if ff and os.path.exists(ff):
            opts["ffmpeg_location"] = ff
        dn = deno_path()
        if dn:
            opts["js_runtimes"] = {"deno": {"path": dn}}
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
            # 같은 해상도면 아이폰에서 잘 열리는 H.264 + AAC 우선
            opts["format_sort"] = ["res", "vcodec:h264", "acodec:aac"]
            opts["merge_output_format"] = "mp4"

        with yt_dlp.YoutubeDL(opts) as ydl:
            raw = ydl.extract_info(item["url"], download=False, process=False)
            if raw.get("_type") == "playlist":
                first = next(iter(raw.get("entries") or []), None)
                if not first:
                    raise RuntimeError("Unsupported URL: 빈 재생목록")
                raw = first
            if raw.get("_type") in (None, "video"):
                send(title=raw.get("title") or item["url"],
                     channel=raw.get("channel") or raw.get("uploader") or "",
                     duration=raw.get("duration"), thumb=thumb_url(raw),
                     webpage=raw.get("webpage_url") or item["url"])
            send(note="받기 시작...")
            info = ydl.process_ie_result(raw, download=True)

        path = None
        for d in info.get("requested_downloads") or []:
            path = d.get("filepath") or path
        path = path or info.get("filepath")
        if kind == "audio" and path and not path.lower().endswith(".mp3"):
            mp3 = os.path.splitext(path)[0] + ".mp3"
            if os.path.exists(mp3):
                path = mp3
        if not path or not os.path.exists(path):
            raise RuntimeError("받은 파일을 찾지 못했습니다.")
        size = os.path.getsize(path)
        if kind == "audio":
            quality, ext = f"{st.get('mp3_quality', '320')}k", "MP3"
        else:
            h, fps = info.get("height"), info.get("fps")
            quality = (f"{h}p" if h else "") + (f" · {int(round(fps))}fps" if fps else "")
            ext = os.path.splitext(path)[1][1:].upper()
        extra = {k: v for k, v in (("title", info.get("title")),
                                   ("channel", info.get("channel") or info.get("uploader")),
                                   ("duration", info.get("duration"))) if v}
        if not self.lib.find(iid):  # 받는 중에 지움
            return
        send(status="done", file=path, size=size, ext=ext, quality=quality, progress=100, note="",
             finished=time.time(), missing=False, **extra)
        log("받기 완료:", os.path.basename(path))
        self.analyzer.add(iid)


# ---------------------------------------------------------------- 재생용 소리 + 코드 분석
_play_lock = threading.Lock()


def playback_file(it):
    """아이폰에서 재생할 소리 파일. MP3/M4A 는 그대로, 영상 등은 소리만 뽑아 M4A 로 만듭니다."""
    src = it.get("file")
    if not src or not os.path.exists(src):
        return None
    ext = os.path.splitext(src)[1].lower()
    if ext in SAFARI_AUDIO:
        return src
    out = PLAY_DIR / f"{it['id']}.m4a"
    with _play_lock:
        if out.exists() and out.stat().st_mtime >= os.path.getmtime(src):
            return str(out)
        PLAY_DIR.mkdir(parents=True, exist_ok=True)
        tmp = PLAY_DIR / f"{it['id']}.tmp.m4a"
        ff = ffmpeg_exe()
        base = [ff, "-v", "error", "-nostdin", "-y", "-i", src, "-vn", "-map", "0:a:0"]
        for codec in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "192k"]):
            p = subprocess.run(base + codec + ["-movflags", "+faststart", "-f", "mp4", str(tmp)],
                               capture_output=True, creationflags=NO_WINDOW)
            if p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
                os.replace(tmp, out)
                return str(out)
        log("재생용 소리 만들기 실패:", p.stderr.decode("utf-8", "replace")[-300:])
        return None


class Analyzer:
    """받은 곡을 한 곡씩 분석합니다 (분석은 따로 프로세스로 실행)."""

    def __init__(self, lib):
        self.lib = lib
        self.cv = threading.Condition()
        self.order = []
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, iid, first=False):
        with self.cv:
            if iid in self.order:
                if not first:
                    return
                self.order.remove(iid)
            self.order.insert(0, iid) if first else self.order.append(iid)
            self.cv.notify()
        self.lib.update(iid, chords_status="queued", chords_note="분석 대기 중", chords_error="")

    def _run(self):
        while True:
            with self.cv:
                while not self.order:
                    self.cv.wait()
                iid = self.order.pop(0)
            it = self.lib.find(iid)
            if not it:
                continue
            try:
                self._analyze(dict(it))
            except Exception as e:
                log("분석 실패:", str(e)[-200:])
                self.lib.update(iid, chords_status="error", chords_note="",
                                chords_error=str(e)[-600:])

    def _analyze(self, it):
        iid = it["id"]
        send = lambda **f: self.lib.update(iid, **f)
        send(chords_status="running", chords_note="재생 준비 중")
        playback_file(it)  # 영상이면 아이폰 재생용 소리를 미리 만들어 둠
        send(chords_note="코드 분석 준비 중")
        CHORD_DIR.mkdir(parents=True, exist_ok=True)
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, CHORDENGINE_MODEL_DIR=str(MODEL_DIR), PYTHONIOENCODING="utf-8")
        flags = NO_WINDOW
        if sys.platform == "win32":
            flags |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
        out = chord_file(iid)
        t0 = time.time()
        proc = subprocess.Popen([console_python(), str(WORKER), it["file"], str(out)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags,
                                text=True, encoding="utf-8", errors="replace")
        err = []
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()
        for line in proc.stdout:
            if line.startswith("STAGE "):
                send(chords_note=line[6:].strip())
        proc.wait()
        if proc.returncode != 0 or not out.exists():
            tail = "".join(err)[-600:].strip()
            raise RuntimeError(tail or f"분석 프로그램이 멈췄습니다 (코드 {proc.returncode}).")
        d = read_json(out, {}) or {}
        send(chords_status="done", chords_key=d.get("key"), chords_bpm=d.get("bpm"),
             chords_engine=d.get("engine"), chords_note="", chords_error="",
             chords_secs=round(time.time() - t0), duration=it.get("duration") or d.get("duration"))
        log(f"분석 완료 ({round(time.time() - t0)}초):", it.get("title"))


# ---------------------------------------------------------------- 웹 서버
LIB: Library = None
DL: Downloader = None
AN: Analyzer = None


def auth_token():
    st = LIB.settings
    return hmac.new(st["secret"].encode(), st["code"].encode(), hashlib.sha256).hexdigest()[:32]


class Handler(BaseHTTPRequestHandler):
    server_version = "ChordDamgiWeb/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 요청마다 찍지 않음
        pass

    # ---------- 도우미 ----------
    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def authed(self):
        if self.is_local():
            return True
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        tok = c.get("cd_auth")
        return bool(tok) and hmac.compare_digest(tok.value, auth_token())

    def send_json(self, data, code=200, extra=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, body, ctype, code=200, cache="no-cache"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, where, cookie=None):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def auth_cookie(self):
        return f"cd_auth={auth_token()}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"

    def read_body(self, limit=1 << 20):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too large")
        return self.rfile.read(n) if n else b""

    def read_json_body(self):
        try:
            return json.loads(self.read_body() or b"{}")
        except Exception:
            return {}

    def send_file(self, path, download_name=None):
        """Range 요청을 지원하는 파일 보내기 (아이폰 사파리는 소리/영상을 조각으로 요청함)."""
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            return self.send_json({"error": "파일이 PC 에 없습니다."}, 404)
        with f:
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            start, end = 0, size - 1
            rng = self.headers.get("Range")
            partial = False
            if rng:
                m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
                if m:
                    a, b = m.group(1), m.group(2)
                    if a == "" and b:
                        start = max(0, size - int(b))
                    else:
                        start = int(a or 0)
                        if b:
                            end = min(int(b), size - 1)
                    if start >= size or start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    partial = True
            length = end - start + 1
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-cache")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download_name:
                ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", download_name) or "file"
                quoted = urllib.parse.quote(download_name)
                self.send_header("Content-Disposition",
                                 f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}")
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = length
            try:
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def static(self, name):
        p = (STATIC / name).resolve()
        if STATIC.resolve() not in p.parents or not p.is_file():
            return self.send_json({"error": "없는 페이지"}, 404)
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript") or ctype.endswith("json"):
            ctype += "; charset=utf-8"
        self.send_bytes(p.read_bytes(), ctype, cache="no-cache")

    # ---------- 요청 처리 ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route_get()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            log("오류:", repr(e))
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    def do_POST(self):
        try:
            self.route_post()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            log("오류:", repr(e))
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    def route_get(self):
        url = urllib.parse.urlsplit(self.path)
        path, qs = url.path, urllib.parse.parse_qs(url.query)
        # QR 코드/주소의 ?code=123456 으로 들어오면 바로 로그인
        if "code" in qs and path == "/":
            if hmac.compare_digest(qs["code"][0], LIB.settings["code"]):
                return self.redirect("/", self.auth_cookie())
            return self.redirect("/")
        if path == "/":
            return self.static("index.html")
        if path in ("/manifest.webmanifest", "/icon-180.png", "/icon-512.png", "/favicon.png"):
            return self.static(path[1:])
        if path == "/connect":
            if not self.is_local():
                return self.redirect("/")
            return self.static("connect.html")
        if path == "/api/connect":
            if not self.is_local():
                return self.send_json({"error": "PC 에서만 볼 수 있습니다."}, 403)
            return self.send_json(connect_info(self.server.server_port))
        if path == "/qr.png":
            if not self.is_local():
                return self.send_json({"error": "PC 에서만 볼 수 있습니다."}, 403)
            png = make_qr((qs.get("t") or [""])[0])
            if not png:
                return self.send_json({"error": "qrcode 없음"}, 404)
            return self.send_bytes(png, "image/png")

        if not self.authed():
            return self.send_json({"error": "login"}, 401)
        if path == "/api/items":
            since = int((qs.get("v") or ["-1"])[0])
            if since == LIB.version:
                return self.send_json({"version": LIB.version, "same": True})
            return self.send_json(LIB.public())
        if path == "/api/info":
            return self.send_json({"folder": LIB.settings.get("folder"), "ytdlp": yt_dlp is not None,
                                   "version": getattr(getattr(yt_dlp, "version", None), "__version__", "")})
        m = re.fullmatch(r"/api/items/([\w-]+)/chords", path)
        if m:
            d = read_json(chord_file(m.group(1)), None)
            if not isinstance(d, dict):
                return self.send_json({"error": "아직 분석 전입니다."}, 404)
            return self.send_json(d)
        m = re.fullmatch(r"/media/([\w-]+)/(audio|video|file)(?:/.*)?", path)
        if m:
            it = LIB.find(m.group(1))
            if not it or not it.get("file") or not os.path.exists(it["file"]):
                return self.send_json({"error": "파일이 PC 에 없습니다."}, 404)
            what = m.group(2)
            if what == "audio":
                p = playback_file(it)
                if not p:
                    return self.send_json({"error": "재생할 소리를 만들지 못했습니다."}, 500)
                return self.send_file(p)
            if what == "video":
                return self.send_file(it["file"])
            name = safe_name(it.get("title") or "곡") + os.path.splitext(it["file"])[1].lower()
            return self.send_file(it["file"], download_name=name)
        self.send_json({"error": "없는 주소"}, 404)

    def route_post(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/login":
            body = self.read_json_body()
            if hmac.compare_digest(str(body.get("code", "")).strip(), LIB.settings["code"]):
                return self.send_json({"ok": True}, extra={"Set-Cookie": self.auth_cookie()})
            time.sleep(1.0)  # 마구 넣어 보기 방지
            return self.send_json({"error": "접속 번호가 틀렸습니다."}, 403)
        if not self.authed():
            return self.send_json({"error": "login"}, 401)

        if path == "/api/download":
            body = self.read_json_body()
            url = str(body.get("url", "")).strip()
            m = re.search(r"https?://\S+", url)  # 공유 문구에 섞여 있어도 주소만
            if m:
                url = m.group(0)
            if not looks_like_url(url):
                return self.send_json({"error": "유튜브 주소가 아닌 것 같아요."}, 400)
            if not url.startswith("http"):
                url = "https://" + url
            kind = "video" if body.get("kind") == "video" else "audio"
            height = body.get("height")
            height = int(height) if kind == "video" and height in RES_CHOICES and height else None
            for it in LIB.items:
                if it["url"] == url and it["kind"] == kind and it["status"] in ("queued", "downloading"):
                    return self.send_json({"error": "이미 받는 중인 주소입니다."}, 409)
            item = {"id": new_id(), "url": url, "kind": kind, "height": height, "title": url,
                    "status": "queued", "note": "받기 대기 중", "created": time.time()}
            LIB.add(item)
            DL.add(item["id"])
            log("받기 요청:", kind, height or "", url)
            return self.send_json({"ok": True, "id": item["id"]})

        if path == "/api/upload":
            return self.upload()

        m = re.fullmatch(r"/api/items/([\w-]+)/(analyze|retry|delete|shift)", path)
        if m:
            iid, action = m.groups()
            it = LIB.find(iid)
            if not it:
                return self.send_json({"error": "목록에 없는 곡입니다."}, 404)
            body = self.read_json_body()
            if action == "analyze":
                if it.get("status") != "done" or it.get("missing"):
                    return self.send_json({"error": "파일이 없어 분석할 수 없습니다."}, 400)
                AN.add(iid, first=True)
            elif action == "retry":
                if not it.get("url"):
                    return self.send_json({"error": "다시 받을 주소가 없습니다."}, 400)
                LIB.update(iid, status="queued", note="받기 대기 중", error="", progress=0)
                DL.add(iid)
            elif action == "shift":
                n = max(-11, min(11, int(body.get("shift") or 0)))
                LIB.update(iid, shift=n)
            elif action == "delete":
                LIB.remove(iid)
                for p in (chord_file(iid), PLAY_DIR / f"{iid}.m4a"):
                    try:
                        p.unlink()
                    except OSError:
                        pass
                if body.get("file") and it.get("file"):
                    try:
                        os.remove(it["file"])
                    except OSError:
                        pass
                log("삭제:", it.get("title"))
            return self.send_json({"ok": True})
        self.send_json({"error": "없는 주소"}, 404)

    def upload(self):
        """아이폰에서 올린 음악/영상 파일 (본문 = 파일 그대로, 이름은 X-Filename 헤더)."""
        n = int(self.headers.get("Content-Length") or 0)
        name = urllib.parse.unquote(self.headers.get("X-Filename") or "file")
        name = safe_name(os.path.basename(name))
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if ext not in VIDEO_EXT | AUDIO_EXT or n <= 0 or n > MAX_UPLOAD:
            self.close_connection = True  # 본문을 읽지 않고 끊음
            msg = "음악/영상 파일만 올릴 수 있어요." if n > 0 else "빈 파일입니다."
            if n > MAX_UPLOAD:
                msg = "파일 크기가 너무 큽니다 (4GB 까지)."
            return self.send_json({"error": msg}, 400, extra={"Connection": "close"})
        folder = Path(LIB.settings.get("folder") or DEFAULT_FOLDER)
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / name
        k = 1
        while dest.exists():
            dest = folder / f"{stem} ({k}){ext}"
            k += 1
        tmp = dest.with_name(dest.name + ".part")
        left = n
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise ConnectionError("업로드가 중간에 끊겼습니다.")
                    f.write(chunk)
                    left -= len(chunk)
            os.replace(tmp, dest)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        is_video = ext in VIDEO_EXT
        item = {"id": new_id(), "url": "", "local": True, "kind": "video" if is_video else "audio",
                "title": stem, "status": "done", "file": str(dest), "size": n, "ext": ext[1:].upper(),
                "channel": "올린 파일", "created": time.time(), "finished": time.time(),
                "duration": media_duration(dest)}
        LIB.add(item)
        AN.add(item["id"])
        log("파일 올림:", dest.name)
        self.send_json({"ok": True, "id": item["id"]})


# ---------------------------------------------------------------- 접속 안내 (PC 화면)
def connect_info(port):
    code = LIB.settings["code"]
    addrs = [{"kind": k, "ip": ip, "url": f"http://{ip}:{port}/", "login": f"http://{ip}:{port}/?code={code}"}
             for k, ip in local_addresses()]
    return {"code": code, "port": port, "addresses": addrs, "folder": LIB.settings.get("folder")}


def make_qr(text):
    try:
        import qrcode
        from io import BytesIO

        img = qrcode.make(text, box_size=8, border=2)
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def main():
    global LIB, DL, AN
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("CHORDAPP_PORT") or 8765))
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    LIB = Library()
    AN = Analyzer(LIB)
    DL = Downloader(LIB, AN)
    keep_awake()
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    except OSError:
        print(f"\n  [안내] {args.port} 번 포트를 이미 쓰고 있습니다. 코드담기 웹 서버가 이미 켜져 있을 수 있어요.")
        print("  이미 켜져 있다면 이 창은 닫아도 됩니다.\n")
        if not args.no_browser:
            webbrowser.open(f"http://localhost:{args.port}/connect")
        time.sleep(8)
        return
    httpd.daemon_threads = True
    info = connect_info(args.port)
    line = "=" * 60
    print(line)
    print(f"  {APP_NAME} 서버가 켜졌습니다. 이 창을 닫으면 서버가 꺼집니다.")
    print(line)
    print(f"  접속 번호: {info['code']}")
    for a in info["addresses"]:
        label = "집 와이파이" if a["kind"] == "home" else "밖에서 (Tailscale)"
        print(f"  {label:14} 아이폰 사파리 주소: {a['url']}")
    if not info["addresses"]:
        print("  [안내] 네트워크 주소를 찾지 못했습니다. 와이파이/랜선 연결을 확인해 주세요.")
    print(f"  받은 파일 저장 폴더(PC): {info['folder']}")
    print(line)
    print("  PC 화면에 뜨는 QR 코드를 아이폰 카메라로 찍으면 바로 접속됩니다.")
    print("  'Windows 보안' 창이 뜨면 [개인 네트워크] 에 체크하고 [허용] 을 눌러 주세요.")
    print(line, flush=True)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://localhost:{args.port}/connect")).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
