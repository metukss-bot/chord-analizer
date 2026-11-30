"""유튜브 다운로더 (윈도우용, 개인/밴드 연습용)

유튜브 주소를 넣고 오디오(MP3) 또는 영상(MP4, 해상도 선택)으로 받습니다.
'유튜브 다운로더 실행.bat' 으로 실행하세요.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import yt_dlp

APP_DIR = Path(__file__).resolve().parent
SETTINGS_FILE = APP_DIR / "settings.json"
BEST = "최고 화질"
DEFAULT_HEIGHTS = [2160, 1440, 1080, 720, 480, 360]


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


def label_for(h):
    names = {2160: "2160p (4K)", 1440: "1440p (2K)", 1080: "1080p (FHD)", 720: "720p (HD)"}
    return names.get(h, f"{h}p")


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(data):
    try:
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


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
        hint = "실행 파일(.bat)을 다시 실행하면 최신 버전으로 업데이트됩니다. 그래도 안 되면 아래 내용을 알려주세요."
    return f"{hint}\n\n{msg[:600]}"


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.busy = False
        self.settings = load_settings()
        self.last_file = None

        root.title("유튜브 다운로더")
        root.resizable(False, False)
        frm = ttk.Frame(root, padding=14)
        frm.grid()

        ttk.Label(frm, text="유튜브 주소").grid(row=0, column=0, sticky="w")
        self.url = tk.StringVar()
        url_entry = ttk.Entry(frm, textvariable=self.url, width=52)
        url_entry.grid(row=1, column=0, columnspan=2, sticky="we")
        url_entry.bind("<Return>", lambda e: self.fetch_info())
        self.fetch_btn = ttk.Button(frm, text="정보 확인", command=self.fetch_info)
        self.fetch_btn.grid(row=1, column=2, padx=(6, 0))
        ttk.Button(frm, text="붙여넣기", command=self.paste).grid(row=1, column=3, padx=(6, 0))

        self.title_var = tk.StringVar(value="주소를 넣고 '정보 확인'을 누르면 받을 수 있는 해상도가 표시됩니다.")
        ttk.Label(frm, textvariable=self.title_var, foreground="#555", wraplength=520).grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(4, 10))

        box = ttk.LabelFrame(frm, text="받을 형식", padding=8)
        box.grid(row=3, column=0, columnspan=4, sticky="we")
        self.kind = tk.StringVar(value=self.settings.get("kind", "audio"))
        ttk.Radiobutton(box, text="오디오 (MP3)", value="audio", variable=self.kind,
                        command=self.update_kind).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(box, text="영상 (MP4)", value="video", variable=self.kind,
                        command=self.update_kind).grid(row=0, column=1, sticky="w", padx=(24, 0))
        ttk.Label(box, text="해상도").grid(row=0, column=2, padx=(24, 4))
        self.res = tk.StringVar(value=BEST)
        self.res_box = ttk.Combobox(box, textvariable=self.res, state="readonly", width=14)
        self.set_heights(DEFAULT_HEIGHTS)
        self.res_box.grid(row=0, column=3)

        ttk.Label(frm, text="저장 폴더").grid(row=4, column=0, sticky="w", pady=(10, 0))
        default_dir = self.settings.get("folder") or str(Path.home() / "Downloads")
        self.folder = tk.StringVar(value=default_dir)
        ttk.Entry(frm, textvariable=self.folder, width=52).grid(row=5, column=0, columnspan=2, sticky="we")
        ttk.Button(frm, text="바꾸기", command=self.pick_folder).grid(row=5, column=2, padx=(6, 0))
        ttk.Button(frm, text="폴더 열기", command=self.open_folder).grid(row=5, column=3, padx=(6, 0))

        self.dl_btn = ttk.Button(frm, text="다운로드", command=self.start_download)
        self.dl_btn.grid(row=6, column=0, columnspan=4, sticky="we", pady=(14, 6), ipady=4)
        self.progress = ttk.Progressbar(frm, length=520, maximum=100)
        self.progress.grid(row=7, column=0, columnspan=4, sticky="we")
        self.status = tk.StringVar(value="준비됨")
        ttk.Label(frm, textvariable=self.status).grid(row=8, column=0, columnspan=4, sticky="w", pady=(4, 0))

        self.update_kind()
        root.after(100, self.poll)
        url_entry.focus()

    # ---------- 화면 ----------
    def set_heights(self, heights):
        self.heights = sorted(set(heights), reverse=True)
        values = [BEST] + [label_for(h) for h in self.heights]
        self.res_box["values"] = values
        if self.res.get() not in values:
            self.res.set(BEST)

    def update_kind(self):
        self.res_box.configure(state="readonly" if self.kind.get() == "video" else "disabled")

    def paste(self):
        try:
            self.url.set(self.root.clipboard_get().strip())
        except tk.TclError:
            pass

    def pick_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder.get() or str(Path.home()))
        if d:
            self.folder.set(d)

    def open_folder(self):
        d = self.folder.get()
        if os.path.isdir(d):
            if sys.platform == "win32":
                if self.last_file and os.path.exists(self.last_file):
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(self.last_file)])
                else:
                    os.startfile(d)
            else:
                subprocess.Popen(["xdg-open", d])

    def set_busy(self, busy, text=None):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.dl_btn.configure(state=state)
        self.fetch_btn.configure(state=state)
        if text:
            self.status.set(text)

    # ---------- 작업 (별도 스레드) ----------
    def fetch_info(self):
        url = self.url.get().strip()
        if not url or self.busy:
            return
        self.set_busy(True, "영상 정보 확인 중...")
        threading.Thread(target=self._fetch_worker, args=(url,), daemon=True).start()

    def _fetch_worker(self, url):
        try:
            with yt_dlp.YoutubeDL({**base_options(), "skip_download": True}) as ydl:
                info = ydl.extract_info(url, download=False)
            heights = [f.get("height") for f in info.get("formats", [])
                       if f.get("height") and f.get("vcodec") not in (None, "none")]
            self.events.put(("info", info.get("title", ""), info.get("duration"), heights))
        except Exception as e:
            self.events.put(("error", friendly_error(e)))

    def start_download(self):
        url = self.url.get().strip()
        if self.busy:
            return
        if not url:
            messagebox.showinfo("유튜브 다운로더", "유튜브 주소를 먼저 넣어 주세요.")
            return
        folder = self.folder.get().strip()
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            messagebox.showerror("유튜브 다운로더", "저장 폴더를 만들 수 없습니다. 다른 폴더를 골라 주세요.")
            return
        kind = self.kind.get()
        height = None
        if kind == "video" and self.res.get() != BEST:
            height = int(self.res.get().split("p")[0])
        self.settings.update(kind=kind, folder=folder)
        save_settings(self.settings)
        self.progress["value"] = 0
        self.set_busy(True, "다운로드 시작...")
        threading.Thread(target=self._download_worker, args=(url, kind, height, folder), daemon=True).start()

    def _download_worker(self, url, kind, height, folder):
        opts = base_options()
        opts["outtmpl"] = os.path.join(folder, "%(title)s.%(ext)s")
        opts["progress_hooks"] = [self._hook]
        opts["postprocessor_hooks"] = [self._pp_hook]
        if kind == "audio":
            opts["format"] = "ba/b"
            opts["postprocessors"] = [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"},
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
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                path = None
                for d in info.get("requested_downloads") or []:
                    path = d.get("filepath") or path
                self.events.put(("done", path, info.get("title", "")))
        except Exception as e:
            self.events.put(("error", friendly_error(e)))

    def _hook(self, d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes", 0)
            pct = done * 100 / total if total else 0
            mb = done / 1048576
            self.events.put(("progress", pct, f"받는 중... {pct:4.0f}%  ({mb:.1f} MB)"))
        elif d["status"] == "finished":
            self.events.put(("progress", 100, "받기 완료, 파일 변환 중..."))

    def _pp_hook(self, d):
        if d["status"] == "started":
            names = {"ExtractAudio": "MP3로 변환 중...", "Merger": "영상과 소리 합치는 중..."}
            text = names.get(d.get("postprocessor"))
            if text:
                self.events.put(("progress", 100, text))

    # ---------- 스레드 → 화면 ----------
    def poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "progress":
                    self.progress["value"] = ev[1]
                    self.status.set(ev[2])
                elif kind == "info":
                    _, title, duration, heights = ev
                    dur = f"  ({int(duration) // 60}:{int(duration) % 60:02d})" if duration else ""
                    self.title_var.set(f"{title}{dur}")
                    if heights:
                        self.set_heights(heights)
                    self.set_busy(False, "정보 확인 완료. 형식을 고르고 다운로드를 누르세요.")
                elif kind == "done":
                    _, path, title = ev
                    self.last_file = path
                    self.progress["value"] = 100
                    name = os.path.basename(path) if path else title
                    self.set_busy(False, f"완료: {name}")
                elif kind == "error":
                    self.set_busy(False, "실패했습니다.")
                    messagebox.showerror("유튜브 다운로더", ev[1])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
