import atexit
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Lock
from urllib.parse import urljoin

import requests
import telebot
from playwright.sync_api import sync_playwright
from requests.adapters import HTTPAdapter
from telebot import apihelper
from urllib3.util.retry import Retry

for proxy_key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(proxy_key, None)

try:
    import pyautogui
    import pygetwindow as gw
    import pyperclip
    import pythoncom
    import win32clipboard
    import win32com.client
    import win32con
    import win32gui

    DESKTOP_AUTOMATION_ERROR = None
except ImportError as import_error:
    DESKTOP_AUTOMATION_ERROR = import_error


BOT_TOKEN = "8658718607:AAFmaweuS_n_a5Ozm4AWL_qQsWfav1a_5JY"
SOURCE_CHANNEL = -1003844759216
REPORT_CHANNEL = -1003506455433
BASE_DIR = os.path.dirname(__file__)
LOCAL_INPUT_DIR = os.path.join(BASE_DIR, "_input")
FFMPEG_CANDIDATES = [
    os.environ.get("AIR_FFMPEG_PATH"),
    os.path.join(BASE_DIR, "ffmpeg.exe"),
]
FFMPEG_PATH = next((candidate for candidate in FFMPEG_CANDIDATES if candidate and os.path.exists(candidate)), FFMPEG_CANDIDATES[1])
FFPROBE_CANDIDATES = [
    os.environ.get("AIR_FFPROBE_PATH"),
    os.path.join(os.path.dirname(FFMPEG_PATH), "ffprobe.exe"),
]
FFPROBE_PATH = next((candidate for candidate in FFPROBE_CANDIDATES if candidate and os.path.exists(candidate)), FFPROBE_CANDIDATES[1])
CHROME_PATH = r"C:\Users\User\AppData\Local\Google\Chrome\Application\chrome.exe"
CHROME_PROFILE_NAME = "Default"
TELEGRAM_WEB_ACCOUNT = 2
UPLOAD_CAPTION = "air aumtiotion"
LOG_FILE = os.path.join(BASE_DIR, "airdw.runtime.log")
PID_FILE = os.path.join(BASE_DIR, "airdw.pid")
PLAYWRIGHT_PROFILE_DIR = os.path.join(BASE_DIR, "chrome_profile_test")
DOWNLOAD_DIR_CANDIDATES = [
    os.environ.get("AIR_DOWNLOAD_DIR"),
    os.path.join(BASE_DIR, "movie_downloads"),
]
AUTO_DELETE_ROOTS = [os.path.join(BASE_DIR, "movie_downloads"), LOCAL_INPUT_DIR]
MEDIA_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm"}
MIN_WORK_FREE_BYTES = 5 * 1024 * 1024 * 1024
MIN_OUTPUT_FREE_BYTES = 3 * 1024 * 1024 * 1024
REPORT_UPLOAD_CONFIRM_TIMEOUT = 5400
UPLOAD_SETTLE_MIN_SECONDS = 15
UPLOAD_SETTLE_MAX_SECONDS = 120
TELEGRAM_WINDOW_KEYWORDS = ("Telegram", "movie mafia")
BROWSER_UPLOAD_ATTEMPTS = 3
LOCAL_BOT_API_STARTER = os.path.join(BASE_DIR, "local_bot_api", "start_local_bot_api.bat")
DEFAULT_LOCAL_BOT_API_BASE = "http://127.0.0.1:8081" if os.path.exists(LOCAL_BOT_API_STARTER) else ""
UPLOAD_MODE = os.environ.get("AIR_UPLOAD_MODE", "local" if DEFAULT_LOCAL_BOT_API_BASE else "browser").strip().lower() or ("local" if DEFAULT_LOCAL_BOT_API_BASE else "browser")
STRICT_LOCAL_UPLOAD = os.environ.get("AIR_STRICT_LOCAL_UPLOAD", "1" if UPLOAD_MODE == "local" and DEFAULT_LOCAL_BOT_API_BASE else "").strip() == "1"
MAX_SINGLE_UPLOAD_BYTES = 1900 * 1024 * 1024
LOCAL_UPLOAD_PROGRESS_STEP_PERCENT = 5
UPLOAD_NAVIGATION_WAIT_SECONDS = 7
TELEGRAM_CHAT_NAME = "movie mafia"
ATTACH_BUTTON_X_RATIO = 0.78
ATTACH_BUTTON_Y_RATIO = 0.89
OPEN_DIALOG_WAIT_SECONDS = 12
PREVIEW_READY_MIN_WAIT_SECONDS = 12
UNIVERSAL_BOT_START_LINK = "https://t.me/universalmoviezonexyzbot?start={start_value}"
FAST_COPY_AUDIO_CODEC = "aac"
FAST_COPY_AUDIO_BITRATE = "192k"
FAST_COPY_AUDIO_CHANNELS = "2"
FAST_COPY_MOVFLAGS = "+faststart"


def get_free_bytes_for_path(path):
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    target = (drive + os.sep) if drive else path
    return shutil.disk_usage(target).free


def choose_download_dir():
    best_dir = None
    best_free = -1
    for candidate in DOWNLOAD_DIR_CANDIDATES:
        if not candidate:
            continue
        try:
            os.makedirs(candidate, exist_ok=True)
            free_bytes = get_free_bytes_for_path(candidate)
        except Exception:
            continue
        if free_bytes > best_free:
            best_dir = candidate
            best_free = free_bytes
        if free_bytes >= MIN_WORK_FREE_BYTES:
            return candidate
    if not best_dir:
        raise RuntimeError("Download/output folder paoya jayni")
    return best_dir


DOWNLOAD_DIR = choose_download_dir()
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def build_job_root(download_dir):
    return os.path.join(BASE_DIR, "movie_downloads")


JOB_ROOT = build_job_root(DOWNLOAD_DIR)
os.makedirs(JOB_ROOT, exist_ok=True)

if DESKTOP_AUTOMATION_ERROR is None:
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.15

apihelper.CONNECT_TIMEOUT = 60
apihelper.READ_TIMEOUT = 3600
apihelper.RETRY_ON_ERROR = True
apihelper.RETRY_ENGINE = 2
apihelper.MAX_RETRIES = 5
apihelper.RETRY_TIMEOUT = 2

telegram_session = requests.Session()
telegram_session.trust_env = False
telegram_retry = Retry(total=5, connect=5, read=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=frozenset(["GET", "POST"]))
telegram_adapter = HTTPAdapter(max_retries=telegram_retry, pool_connections=20, pool_maxsize=20)
telegram_session.mount("https://", telegram_adapter)
telegram_session.mount("http://", telegram_adapter)
telegram_session.proxies.clear()
apihelper.proxy = {}
apihelper.session = telegram_session

bot = telebot.TeleBot(BOT_TOKEN, skip_pending=True, threaded=True, num_threads=4)

REPORT_LOCK = Lock()
LAST_REPORT = {"text": None, "time": 0}
PROCESSED_MESSAGES = set()
INSTANCE_SOCKET = None
PENDING_UPLOADS = []
PENDING_UPLOAD_LOCK = Lock()
USE_REPORT_UPLOAD_CONFIRMATION = False

LOCAL_BOT_API_BASE = os.environ.get("AIR_LOCAL_BOT_API_URL", DEFAULT_LOCAL_BOT_API_BASE).strip().rstrip("/")
if LOCAL_BOT_API_BASE:
    apihelper.API_URL = f"{LOCAL_BOT_API_BASE}/bot{{0}}/{{1}}"
    apihelper.FILE_URL = f"{LOCAL_BOT_API_BASE}/file/bot{{0}}/{{1}}"


def escape_html(text):
    return html.escape(str(text), quote=False)


def log_status(message):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", errors="backslashreplace").decode("ascii"), flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as log_file:
        log_file.write(line + "\n")


def format_size(num_bytes):
    units = ["B", "KB", "MB", "GB"]
    size = float(num_bytes)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024


class UploadProgressFile:
    def __init__(self, file_path, on_progress=None):
        self.file_path = file_path
        self.file = open(file_path, "rb")
        self.total_size = os.path.getsize(file_path)
        self.on_progress = on_progress
        self.sent_bytes = 0
        self.last_percent = -1

    def read(self, size=-1):
        if size is None or size < 0 or size > 512 * 1024:
            size = 512 * 1024
        chunk = self.file.read(size)
        if chunk:
            self.sent_bytes += len(chunk)
            self._notify()
        elif self.total_size == 0:
            self._emit(100)
        return chunk

    def _notify(self):
        if self.total_size <= 0:
            percent = 100
        else:
            percent = min(100, int((self.sent_bytes * 100) / self.total_size))
        self._emit(percent)

    def _emit(self, percent):
        if not self.on_progress:
            return
        if percent < 100 and self.last_percent >= 0 and percent < self.last_percent + LOCAL_UPLOAD_PROGRESS_STEP_PERCENT:
            return
        self.last_percent = percent
        try:
            self.on_progress(self.sent_bytes, self.total_size, percent)
        except Exception:
            pass

    def __len__(self):
        return self.total_size

    def seek(self, offset, whence=0):
        return self.file.seek(offset, whence)

    def tell(self):
        return self.file.tell()

    def close(self):
        return self.file.close()

    def __getattr__(self, name):
        return getattr(self.file, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


def sanitize_fs_name(value, fallback="item", max_length=80):
    cleaned = re.sub(r'[<>:"/\\|?*]+', " ", str(value or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-_")
    if not cleaned:
        cleaned = fallback
    return cleaned[:max_length].rstrip(" .-_") or fallback


def ensure_unique_path(path):
    base_path = path
    counter = 2
    while os.path.exists(path):
        root, ext = os.path.splitext(base_path)
        suffix = f"_{counter}"
        path = f"{root}{suffix}{ext}" if ext else f"{base_path}{suffix}"
        counter += 1
    return path


def get_job_dir_for_path(path):
    abs_path = os.path.abspath(path)
    job_root = os.path.abspath(JOB_ROOT)
    if abs_path == job_root:
        return abs_path
    if abs_path.startswith(job_root + os.sep):
        relative_path = os.path.relpath(abs_path, job_root)
        if os.sep not in relative_path:
            if os.path.isdir(abs_path):
                return abs_path
            return job_root
        first_segment = relative_path.split(os.sep, 1)[0]
        return os.path.join(job_root, first_segment)
    return os.path.dirname(abs_path)


def create_job_folder(source_hint):
    folder_name = f"{time.strftime('%Y%m%d_%H%M%S')}_{sanitize_fs_name(source_hint, fallback='job', max_length=50)}"
    folder_path = ensure_unique_path(os.path.join(JOB_ROOT, folder_name))
    os.makedirs(folder_path, exist_ok=True)
    return folder_path


def build_copied_name(source_path, copy_tag):
    stem, ext = os.path.splitext(os.path.basename(source_path))
    safe_stem = sanitize_fs_name(stem, fallback="file")
    safe_tag = sanitize_fs_name(copy_tag, fallback="copy", max_length=24)
    return f"{safe_stem}__{safe_tag}{ext}"


def stage_file_copy(source_path, source_hint=None, copy_tag="source"):
    job_dir = create_job_folder(source_hint or os.path.basename(source_path))
    copied_name = build_copied_name(source_path, copy_tag)
    copied_path = ensure_unique_path(os.path.join(job_dir, copied_name))
    shutil.copy2(source_path, copied_path)
    return copied_path, job_dir


def append_job_summary(job_dir, lines):
    if not job_dir:
        return None
    summary_path = os.path.join(job_dir, "job_summary.txt")
    with open(summary_path, "a", encoding="utf-8") as summary_file:
        for line in lines:
            summary_file.write(f"{line}\n")
        summary_file.write("\n")
    return summary_path


def safe_send_message(text, parse_mode=None):
    with REPORT_LOCK:
        now = time.time()
        if LAST_REPORT["text"] == text and now - LAST_REPORT["time"] < 5:
            log_status(f"Duplicate report skipped: {text}")
            return None
        LAST_REPORT["text"] = text
        LAST_REPORT["time"] = now

    log_status(f"REPORT: {text}")
    try:
        if LOCAL_BOT_API_BASE and not is_local_bot_api_reachable():
            ensure_local_bot_api_ready()
        return bot.send_message(REPORT_CHANNEL, text, parse_mode=parse_mode)
    except Exception as send_error:
        log_status(f"Report send failed: {send_error}")
        return None


def safe_edit_message(message_id, text, parse_mode=None):
    if not message_id:
        return True
    try:
        if LOCAL_BOT_API_BASE and not is_local_bot_api_reachable():
            ensure_local_bot_api_ready()
        bot.edit_message_text(chat_id=REPORT_CHANNEL, message_id=message_id, text=text, parse_mode=parse_mode)
    except Exception as edit_error:
        log_status(f"Edit message skipped/failed: {edit_error}")


def acquire_single_instance():
    global INSTANCE_SOCKET
    INSTANCE_SOCKET = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        INSTANCE_SOCKET.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        INSTANCE_SOCKET.bind(("127.0.0.1", 47291))
        INSTANCE_SOCKET.listen(1)
    except OSError:
        raise RuntimeError("Another bot instance is already running")
    write_pid_file()


def write_pid_file():
    with open(PID_FILE, "w", encoding="utf-8") as pid_file:
        pid_file.write(str(os.getpid()))


def cleanup_pid_file():
    try:
        if os.path.exists(PID_FILE):
            with open(PID_FILE, "r", encoding="utf-8") as pid_file:
                recorded_pid = pid_file.read().strip()
            if recorded_pid == str(os.getpid()):
                os.remove(PID_FILE)
    except Exception:
        pass


atexit.register(cleanup_pid_file)


def ensure_desktop_automation_ready():
    if DESKTOP_AUTOMATION_ERROR is not None:
        raise RuntimeError("Desktop automation module missing. Install: pyautogui pygetwindow pyperclip pywin32") from DESKTOP_AUTOMATION_ERROR
    if not os.path.exists(CHROME_PATH):
        raise RuntimeError(f"Chrome paoya jayni: {CHROME_PATH}")
    if not os.path.isdir(PLAYWRIGHT_PROFILE_DIR):
        raise RuntimeError(f"Playwright Chrome profile paoya jayni: {PLAYWRIGHT_PROFILE_DIR}")


def is_local_bot_api_reachable():
    if not LOCAL_BOT_API_BASE:
        return False
    try:
        response = telegram_session.get(f"{LOCAL_BOT_API_BASE}/bot{BOT_TOKEN}/getMe", timeout=(5, 10))
        if not response.ok:
            return False
        payload = response.json()
        return bool(payload.get("ok"))
    except Exception:
        return False


def ensure_local_bot_api_ready():
    if not LOCAL_BOT_API_BASE:
        raise RuntimeError("Local Bot API configured na")
    if is_local_bot_api_reachable():
        return
    if not os.path.exists(LOCAL_BOT_API_STARTER):
        raise RuntimeError(f"Local Bot API starter paoya jayni: {LOCAL_BOT_API_STARTER}")

    log_status("Local Bot API unreachable, starter run hocche")
    try:
        subprocess.run(
            ["cmd", "/c", LOCAL_BOT_API_STARTER],
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError((error.stderr or error.stdout or "Local Bot API start fail").strip())

    deadline = time.time() + 30
    while time.time() < deadline:
        if is_local_bot_api_reachable():
            return
        time.sleep(1)
    raise RuntimeError("Local Bot API start holo na")


@contextmanager
def com_initialized():
    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def get_report_channel_web_url():
    channel_text = str(REPORT_CHANNEL)
    if channel_text.startswith("-100"):
        web_chat_id = "-" + channel_text[4:]
    else:
        web_chat_id = channel_text
    return f"https://web.telegram.org/k/?account={TELEGRAM_WEB_ACCOUNT}#{web_chat_id}"


def list_telegram_windows():
    windows = []
    for window in gw.getAllWindows():
        title = (window.title or "").strip()
        if title and "Chrome" in title and any(keyword.lower() in title.lower() for keyword in TELEGRAM_WINDOW_KEYWORDS):
            windows.append(window)
    return windows


def find_existing_telegram_window():
    windows = list_telegram_windows()
    if not windows:
        return None
    for window in windows:
        title = (window.title or "").lower()
        if TELEGRAM_CHAT_NAME in title:
            return window._hWnd
    return windows[0]._hWnd


def open_upload_channel_window():
    existing_hwnd = find_existing_telegram_window()
    if existing_hwnd and win32gui.IsWindow(existing_hwnd):
        return existing_hwnd

    before_hwnds = {window._hWnd for window in list_telegram_windows()}
    subprocess.Popen([CHROME_PATH, f"--profile-directory={CHROME_PROFILE_NAME}", "--new-window", get_report_channel_web_url()])

    deadline = time.time() + 20
    newest_window = None
    while time.time() < deadline:
        for window in list_telegram_windows():
            if window._hWnd not in before_hwnds:
                newest_window = window
                break
        if newest_window:
            break
        time.sleep(0.5)

    if newest_window is None:
        windows = list_telegram_windows()
        if not windows:
            raise RuntimeError("Telegram Web window paoya jayni")
        newest_window = windows[0]

    try:
        newest_window.maximize()
    except Exception:
        pass
    return newest_window._hWnd


def ensure_upload_channel_window(hwnd=None):
    if hwnd is None or not win32gui.IsWindow(hwnd):
        hwnd = find_existing_telegram_window()
    if hwnd is None or not win32gui.IsWindow(hwnd):
        hwnd = open_upload_channel_window()
    bring_window_to_front(hwnd)
    time.sleep(0.8)
    ensure_exact_upload_url(hwnd)
    return hwnd


def bring_window_to_front(hwnd):
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError("Browser window ar khuje paoya jacche na")
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.3)
    with com_initialized():
        shell = win32com.client.Dispatch("WScript.Shell")
        shell.SendKeys("%")
    win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.5)


def get_window_rect(hwnd):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return left, top, right, bottom


def click_relative(hwnd, x_ratio, y_ratio):
    left, top, right, bottom = get_window_rect(hwnd)
    x_pos = int(left + (right - left) * x_ratio)
    y_pos = int(top + (bottom - top) * y_ratio)
    pyautogui.click(x_pos, y_pos)


def click_absolute(x_pos, y_pos):
    pyautogui.click(int(x_pos), int(y_pos))


def set_file_clipboard(file_path):
    file_path_w = file_path.replace("/", "\\")
    dropfiles = ("\0".join([file_path_w]) + "\0\0").encode("utf-16le")
    data = b"\x14\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00" + dropfiles
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_HDROP, data)
    finally:
        win32clipboard.CloseClipboard()


def write_text(text):
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")


def read_text_from_clipboard():
    try:
        return pyperclip.paste() or ""
    except Exception:
        return ""


def get_current_browser_url(hwnd):
    bring_window_to_front(hwnd)
    time.sleep(0.3)
    pyautogui.hotkey("ctrl", "l")
    time.sleep(0.2)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.2)
    return read_text_from_clipboard().strip()


def ensure_exact_upload_url(hwnd):
    target_url = get_report_channel_web_url()
    current_url = get_current_browser_url(hwnd)
    if current_url == target_url:
        pyautogui.press("esc")
        time.sleep(0.2)
        return
    write_text(target_url)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(UPLOAD_NAVIGATION_WAIT_SECONDS)
    pyautogui.press("esc")
    time.sleep(0.3)


def focus_telegram_message_area(hwnd):
    bring_window_to_front(hwnd)
    time.sleep(0.6)
    pyautogui.press("esc")
    time.sleep(0.2)
    click_relative(hwnd, 0.52, 0.95)
    time.sleep(0.5)


def find_open_dialog_window():
    for window in gw.getAllWindows():
        title = (window.title or "").strip().lower()
        if title == "open" or title.endswith("open"):
            return window._hWnd
    return None


def wait_for_open_dialog(timeout_seconds=OPEN_DIALOG_WAIT_SECONDS):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        hwnd = find_open_dialog_window()
        if hwnd and win32gui.IsWindow(hwnd):
            return hwnd
        time.sleep(0.3)
    raise RuntimeError("Open dialog paoya jayni")


def attach_video_via_dialog(hwnd, file_path):
    bring_window_to_front(hwnd)
    time.sleep(0.5)
    pyautogui.press("esc")
    time.sleep(0.2)

    left, top, right, bottom = get_window_rect(hwnd)
    attach_x = int(left + (right - left) * ATTACH_BUTTON_X_RATIO)
    attach_y = int(top + (bottom - top) * ATTACH_BUTTON_Y_RATIO)
    click_absolute(attach_x, attach_y)
    time.sleep(0.8)

    # Screenshot flow: attach menu খুলে প্রথম item "Photo or Video" select
    pyautogui.press("enter")
    dialog_hwnd = wait_for_open_dialog()
    bring_window_to_front(dialog_hwnd)

    # File dialog-এ File name box-এ full path দিয়ে Open
    pyautogui.hotkey("alt", "n")
    time.sleep(0.3)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.2)
    pyautogui.press("backspace")
    time.sleep(0.2)
    write_text(file_path)
    time.sleep(0.3)
    pyautogui.press("enter")

    # Preview ready হওয়া পর্যন্ত একটু wait
    file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
    preview_wait = max(PREVIEW_READY_MIN_WAIT_SECONDS, min(25, int(file_size_mb / 12)))
    time.sleep(preview_wait)


def fill_caption_and_send(hwnd, caption):
    bring_window_to_front(hwnd)
    time.sleep(0.4)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.2)
    pyautogui.press("backspace")
    time.sleep(0.2)
    write_text(caption)
    time.sleep(0.5)
    pyautogui.press("tab")
    time.sleep(0.3)
    pyautogui.press("enter")
    time.sleep(1)


def browser_upload_wait_seconds(file_path):
    file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
    return max(UPLOAD_SETTLE_MIN_SECONDS, min(UPLOAD_SETTLE_MAX_SECONDS, int(file_size_mb / 5) + 10))


def upload_confirm_wait_seconds(file_path):
    return max(180, browser_upload_wait_seconds(file_path) + 120)


def preview_ready_wait_seconds(file_path):
    file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
    return max(6, min(18, int(file_size_mb / 20) + 4))


def post_link_settle_wait_seconds(file_path):
    file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
    return max(120, min(600, int(file_size_mb / 2) + 60))


def snapshot_chat_bubbles(page):
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('.bubble')).map(b => ({
            mid: b.getAttribute('data-mid'),
            peer: b.getAttribute('data-peer-id'),
            ts: b.getAttribute('data-timestamp'),
            cls: b.className,
            text: (b.innerText || '').slice(0, 300),
            hasVideoTime: !!b.querySelector('.video-time'),
            hasVideoPlay: !!b.querySelector('.video-play, .video-play-icon, .btn-circle.video-play'),
            hasMedia: !!b.querySelector('.media-inner, .album-item, .document-container, .document, .media-container')
        }))"""
    )


def normalize_message_mid(mid_value):
    if mid_value is None:
        return None
    numeric_mid = int(float(str(mid_value)))
    if numeric_mid >= 2 ** 32:
        numeric_mid -= 2 ** 32
    return numeric_mid


def build_telegram_message_link(peer_id, mid_value):
    normalized_mid = normalize_message_mid(mid_value)
    if normalized_mid is None:
        return None

    peer_text = str(peer_id or "")
    if peer_text.startswith("-100"):
        chat_id = peer_text[4:]
        return f"https://t.me/c/{chat_id}/{normalized_mid}"
    if peer_text.startswith("-"):
        chat_id = peer_text[1:]
        return f"https://t.me/c/{chat_id}/{normalized_mid}"
    return None


def extract_start_value_from_message(message_link=None, mid_value=None):
    normalized_mid = normalize_message_mid(mid_value)
    if normalized_mid is not None:
        return str(normalized_mid)

    match = re.search(r"/(\d+)(?:\?.*)?$", message_link or "")
    if match:
        return match.group(1)
    return None


def build_universal_start_link(message_link=None, mid_value=None):
    start_value = extract_start_value_from_message(message_link=message_link, mid_value=mid_value)
    if not start_value:
        return None
    return UNIVERSAL_BOT_START_LINK.format(start_value=start_value)


def wait_for_uploaded_message(page, caption, existing_mids, timeout_seconds):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        for bubble in snapshot_chat_bubbles(page):
            bubble_mid = bubble.get("mid")
            bubble_text = bubble.get("text") or ""
            if not bubble_mid or bubble_mid in existing_mids:
                continue
            if caption not in bubble_text:
                continue
            if not bubble.get("hasVideoTime") or not bubble.get("hasMedia"):
                continue
            bubble["message_link"] = build_telegram_message_link(bubble.get("peer"), bubble_mid)
            bubble["bot_start_link"] = build_universal_start_link(message_link=bubble.get("message_link"), mid_value=bubble_mid)
            return bubble
        page.wait_for_timeout(3000)
    return None


def open_exact_telegram_chat(page):
    target_url = get_report_channel_web_url()
    for _ in range(2):
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        if page.url == target_url:
            return
    raise RuntimeError(f"Target Telegram link stable thakche na: {page.url}")


def close_active_popup_if_needed(page):
    popup_close = page.locator(".popup.active .popup-close").first
    try:
        if popup_close.is_visible(timeout=1000):
            popup_close.click()
            page.wait_for_timeout(500)
    except Exception:
        pass


def upload_file_via_playwright(page, file_path, caption):
    attach_button = page.locator("attach-menu-button.attach-file").first
    attach_button.wait_for(state="visible", timeout=20000)
    attach_button.click()
    page.wait_for_timeout(700)

    with page.expect_file_chooser(timeout=10000) as chooser_info:
        page.locator(".btn-menu-item", has_text="Photo or Video").last.click(force=True)
    chooser_info.value.set_files(file_path)

    popup = page.locator(".popup.popup-send-photo.active").first
    popup.wait_for(state="visible", timeout=20000)
    page.wait_for_timeout(preview_ready_wait_seconds(file_path) * 1000)

    caption_input = popup.locator(".popup-input-container [contenteditable='true']").first
    caption_input.click()
    caption_input.fill(caption)
    page.wait_for_timeout(600)

    popup.locator("button.btn-primary.btn-color-primary", has_text="SEND").click()
    popup.wait_for(state="hidden", timeout=30000)
    page.wait_for_timeout(browser_upload_wait_seconds(file_path) * 1000)


def register_pending_upload(caption, expected_file_name):
    pending = {
        "caption": re.sub(r"\s+", " ", caption or "").strip(),
        "expected_file_name": (expected_file_name or "").lower(),
        "created_at": int(time.time()),
        "event": Event(),
        "message": None,
    }
    with PENDING_UPLOAD_LOCK:
        PENDING_UPLOADS.append(pending)
    return pending


def unregister_pending_upload(pending):
    with PENDING_UPLOAD_LOCK:
        if pending in PENDING_UPLOADS:
            PENDING_UPLOADS.remove(pending)


def capture_report_upload_confirmation(message):
    if message.chat.id != REPORT_CHANNEL:
        return False
    if not getattr(message, "video", None) and not getattr(message, "document", None):
        return False

    actual_caption = re.sub(r"\s+", " ", (message.caption or "")).strip()
    actual_file_name = ""
    if getattr(message, "video", None) and getattr(message.video, "file_name", None):
        actual_file_name = message.video.file_name.lower()
    if not actual_file_name and getattr(message, "document", None) and getattr(message.document, "file_name", None):
        actual_file_name = message.document.file_name.lower()

    with PENDING_UPLOAD_LOCK:
        for pending in list(PENDING_UPLOADS):
            if message.date and message.date + 60 < pending["created_at"]:
                continue
            if pending["caption"] != actual_caption:
                continue
            if pending["expected_file_name"] and actual_file_name and pending["expected_file_name"] not in actual_file_name:
                continue
            pending["message"] = message
            pending["event"].set()
            return True
    return False


def wait_for_upload_confirmation(pending, timeout_seconds=None):
    confirmed = pending["event"].wait(timeout_seconds or REPORT_UPLOAD_CONFIRM_TIMEOUT)
    message = pending.get("message")
    unregister_pending_upload(pending)
    if confirmed and message:
        return message
    return None


def is_media_file(file_path):
    return os.path.splitext(file_path)[1].lower() in MEDIA_EXTENSIONS


def is_generated_output(file_path):
    file_name = os.path.basename(file_path).lower()
    return file_name.endswith("_fixed.mp4") or bool(re.search(r"_part\d+\.mp4$", file_name))


def is_zip_file(file_path):
    return os.path.splitext(file_path)[1].lower() == ".zip"


def collect_media_files(root_dir):
    media_files = []
    for root, _, files in os.walk(root_dir):
        for file_name in files:
            full_path = os.path.join(root, file_name)
            if is_media_file(full_path) and not is_generated_output(full_path):
                media_files.append(full_path)
    media_files.sort()
    return media_files


def path_is_auto_delete_target(path):
    abs_path = os.path.abspath(path)
    for root in AUTO_DELETE_ROOTS:
        root_path = os.path.abspath(root)
        if abs_path == root_path or abs_path.startswith(root_path + os.sep):
            return True
    return False


def path_is_cleanup_target(path):
    if not path:
        return False
    abs_path = os.path.abspath(path)
    job_root = os.path.abspath(JOB_ROOT)
    if abs_path == job_root or abs_path.startswith(job_root + os.sep):
        return True
    return path_is_auto_delete_target(abs_path)


def delete_file_if_exists(path):
    if path and os.path.exists(path):
        os.remove(path)
        log_status(f"Deleted file: {path}")
        return True
    return False


def delete_tree_if_exists(path):
    if path and os.path.isdir(path):
        shutil.rmtree(path)
        log_status(f"Deleted directory: {path}")
        return True
    return False


def delete_empty_dir_if_exists(path):
    if path and os.path.isdir(path):
        try:
            if not os.listdir(path):
                os.rmdir(path)
                log_status(f"Deleted empty directory: {path}")
        except Exception:
            pass


def cleanup_job_dir_if_possible(job_dir):
    if not job_dir or not os.path.isdir(job_dir):
        return True
    summary_path = os.path.join(job_dir, "job_summary.txt")
    if os.path.exists(summary_path):
        delete_file_if_exists(summary_path)
    delete_empty_dir_if_exists(job_dir)
    return not os.path.exists(job_dir)


def normalize_cleanup_family_stem(file_path):
    stem = os.path.splitext(os.path.basename(file_path or ""))[0]
    stem = re.sub(r"(_Fixed|_Part\d+)$", "", stem, flags=re.IGNORECASE)
    return stem.strip().lower()


def collect_related_folder_media_files(anchor_file):
    if not anchor_file:
        return []
    anchor_dir = os.path.dirname(os.path.abspath(anchor_file))
    if not os.path.isdir(anchor_dir):
        return []
    anchor_family = normalize_cleanup_family_stem(anchor_file)
    if not anchor_family:
        return []

    related_files = []
    for entry in os.scandir(anchor_dir):
        if not entry.is_file():
            continue
        ext = os.path.splitext(entry.name)[1].lower()
        if ext not in {".mkv", ".mp4"}:
            continue
        if normalize_cleanup_family_stem(entry.name) != anchor_family:
            continue
        related_files.append(entry.path)
    return sorted(related_files)


def cleanup_uploaded_files(source_file, converted_files, zip_file=None, extract_dir=None, batch_complete=False):
    deleted_paths = []
    seen_paths = set()

    def remember_delete(path):
        normalized = os.path.abspath(path)
        if normalized not in seen_paths:
            seen_paths.add(normalized)
            deleted_paths.append(path)

    for file_path in converted_files or []:
        if path_is_cleanup_target(file_path) and delete_file_if_exists(file_path):
            remember_delete(file_path)
    extra_candidates = set()
    for file_path in converted_files or []:
        base_name = os.path.basename(file_path)
        match = re.match(r"(.+)_Part\d+\.mp4$", base_name, re.IGNORECASE)
        if match:
            extra_candidates.add(os.path.join(os.path.dirname(file_path), f"{match.group(1)}_Fixed.mp4"))
    for candidate in extra_candidates:
        if path_is_cleanup_target(candidate) and delete_file_if_exists(candidate):
            remember_delete(candidate)
    if source_file and path_is_cleanup_target(source_file) and delete_file_if_exists(source_file):
        remember_delete(source_file)
    for anchor_file in [source_file] + list(converted_files or []):
        for candidate in collect_related_folder_media_files(anchor_file):
            if delete_file_if_exists(candidate):
                remember_delete(candidate)
    if batch_complete and zip_file and path_is_cleanup_target(zip_file) and delete_file_if_exists(zip_file):
        remember_delete(zip_file)
    if batch_complete and extract_dir and path_is_cleanup_target(extract_dir) and delete_tree_if_exists(extract_dir):
        remember_delete(extract_dir)
    cleanup_anchor = source_file or ((converted_files or [None])[0])
    if cleanup_anchor:
        delete_empty_dir_if_exists(get_job_dir_for_path(cleanup_anchor))
    return deleted_paths


def prepare_source_files(source_file):
    if is_zip_file(source_file):
        extract_parent = os.path.dirname(os.path.abspath(source_file))
        extract_dir = os.path.join(extract_parent, f"{os.path.splitext(os.path.basename(source_file))[0]}_extracted")
        if os.path.isdir(extract_dir):
            shutil.rmtree(extract_dir)
        os.makedirs(extract_dir, exist_ok=True)
        safe_send_message(f"📦 <b>ZIP detect হয়েছে</b>\nফাইল: <b>{escape_html(os.path.basename(source_file))}</b>\nএখন unzip হচ্ছে...", parse_mode="HTML")
        with zipfile.ZipFile(source_file, "r") as zip_ref:
            zip_ref.extractall(extract_dir)

        media_files = collect_media_files(extract_dir)
        if not media_files:
            raise RuntimeError("ZIP unzip হয়েছে, কিন্তু ভিতরে video file পাওয়া যায়নি")

        safe_send_message(f"✅ <b>ZIP unzip শেষ</b>\nভিতরে {len(media_files)} ta video পাওয়া গেছে।", parse_mode="HTML")
        job_dir = get_job_dir_for_path(source_file)
        append_job_summary(
            job_dir,
            [
                f"ZIP source: {source_file}",
                f"Extracted to: {extract_dir}",
                f"Detected media files: {len(media_files)}",
            ],
        )
        return media_files, {"zip_file": source_file, "extract_dir": extract_dir, "job_dir": job_dir}

    if is_media_file(source_file):
        job_dir = get_job_dir_for_path(source_file)
        append_job_summary(job_dir, [f"Media source: {source_file}"])
        return [source_file], {"zip_file": None, "extract_dir": None, "job_dir": job_dir}

    raise RuntimeError(f"Unsupported file type: {os.path.basename(source_file)}")


def build_source_label(file_path):
    label = os.path.splitext(os.path.basename(file_path))[0]
    label = re.sub(r"(_Fixed|_Part\d+)$", "", label, flags=re.IGNORECASE)
    label = re.sub(r"\s+", " ", label.replace("_", " ")).strip()
    return label


def clean_release_label(label):
    cleaned = re.sub(r"^(?:MovieLinkBD\.com\s*-\s*)", "", label, flags=re.IGNORECASE)
    cleaned = cleaned.replace(".", " ")
    cleaned = re.sub(r"\[[^\]]*\]", "", cleaned)
    cleaned = re.sub(r"\b(360p|480p|720p|1080p|2160p|x264|h264|h265|HEVC|WEB-DL|WEBRip|BluRay|AAC|EAC3|ESub|Multi|Dual|COMPLETED)\b.*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return cleaned or label


def extract_episode_marker(label):
    for pattern in [r"(S\d{1,2}E\d{1,3})", r"((?:EP|Ep|Episode)\s*\d{1,4})", r"(\bE\d{1,3}\b)"]:
        match = re.search(pattern, label, re.IGNORECASE)
        if match:
            marker = match.group(1).strip()
            marker = re.sub(r"^Episode", "Ep", marker, flags=re.IGNORECASE)
            return marker.upper().replace("EP", "Ep", 1)
    return ""


def extract_series_title(label):
    cleaned = clean_release_label(label)
    split_match = re.search(r"(S\d{1,2}E\d{1,3}|(?:EP|Ep|Episode)\s*\d{1,4}|\bE\d{1,3}\b)", cleaned, re.IGNORECASE)
    title = cleaned[: split_match.start()] if split_match else cleaned
    title = re.sub(r"\s+", " ", title).strip(" -_")
    return title or cleaned


def build_episode_display_label(file_path):
    source_label = build_source_label(file_path)
    title = extract_series_title(source_label)
    episode_marker = extract_episode_marker(source_label)
    if title and episode_marker:
        return f"{title} - {episode_marker}"
    return title or source_label


def get_companion_source_files(file_path):
    base_name = os.path.basename(file_path)
    directory = os.path.dirname(file_path)
    stem, ext = os.path.splitext(base_name)
    candidates = []

    original_stem = re.sub(r"(_Fixed|_Part\d+)$", "", stem, flags=re.IGNORECASE)
    if original_stem != stem:
        for source_ext in [".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm"]:
            candidate = os.path.join(directory, original_stem + source_ext)
            if os.path.exists(candidate) and os.path.abspath(candidate) != os.path.abspath(file_path):
                candidates.append(candidate)

    unique_candidates = []
    seen = set()
    for candidate in candidates:
        key = os.path.abspath(candidate).lower()
        if key not in seen:
            seen.add(key)
            unique_candidates.append(candidate)
    return unique_candidates


def get_output_directory(input_file):
    input_dir = os.path.dirname(os.path.abspath(input_file))
    try:
        if get_free_bytes_for_path(input_dir) >= MIN_OUTPUT_FREE_BYTES:
            return input_dir
    except Exception:
        pass
    return DOWNLOAD_DIR


def build_output_name(input_file, suffix):
    base_name = os.path.splitext(os.path.basename(input_file))[0]
    return os.path.join(get_output_directory(input_file), f"{base_name}{suffix}.mp4")


def seconds_to_ffmpeg_timestamp(total_seconds):
    total_seconds = max(0, int(total_seconds))
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def split_converted_file_by_size(converted_file, source_file, duration):
    total_size = os.path.getsize(converted_file)
    if total_size <= MAX_SINGLE_UPLOAD_BYTES or duration <= 0:
        return [converted_file]

    safe_send_message(
        f"✂️ <b>ফাইল বড়, তাই part হচ্ছে...</b>\nসাইজ: {format_size(total_size)}\nSingle upload limit: {format_size(MAX_SINGLE_UPLOAD_BYTES)}",
        parse_mode="HTML",
    )

    outputs = []
    start_seconds = 0
    part_index = 1
    estimated_part_seconds = max(60, int(duration * (MAX_SINGLE_UPLOAD_BYTES / float(total_size))))

    while start_seconds < duration:
        remaining_seconds = max(0, int(duration - start_seconds))
        if remaining_seconds <= 0:
            break

        part_seconds = remaining_seconds if remaining_seconds <= estimated_part_seconds else estimated_part_seconds
        if remaining_seconds - part_seconds < 60:
            part_seconds = remaining_seconds

        output_file = ensure_unique_path(build_output_name(source_file, f"_Part{part_index}"))

        while True:
            start_offset = seconds_to_ffmpeg_timestamp(start_seconds) if start_seconds > 0 else None
            length = None if part_seconds >= remaining_seconds else seconds_to_ffmpeg_timestamp(part_seconds)
            convert_segment(
                converted_file,
                output_file,
                f"Part {part_index} কনভার্ট চলছে",
                part_seconds,
                start_offset=start_offset,
                length=length,
            )
            part_size = os.path.getsize(output_file)
            if part_size <= MAX_SINGLE_UPLOAD_BYTES or part_seconds <= 120:
                break
            delete_file_if_exists(output_file)
            part_seconds = max(120, int(part_seconds * (MAX_SINGLE_UPLOAD_BYTES / float(part_size)) * 0.98))

        outputs.append(output_file)
        start_seconds += part_seconds
        part_index += 1

    return outputs


def get_video_duration(file_path):
    if os.path.exists(FFPROBE_PATH):
        try:
            result = subprocess.run(
                [
                    FFPROBE_PATH,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    file_path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            value = (result.stdout or "").strip()
            if value:
                return max(0, float(value))
        except Exception as error:
            log_status(f"ffprobe duration read fail: {error}")
    try:
        result = subprocess.run([FFMPEG_PATH, "-i", file_path], stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        match = re.search(r"Duration: (\d{2}):(\d{2}):(\d{2}\.\d{2})", result.stderr)
        if match:
            hours, minutes, seconds = match.groups()
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except Exception as error:
        log_status(f"Duration read fail: {error}")
    return 0


def get_video_dimensions(file_path):
    if not os.path.exists(FFPROBE_PATH):
        return 0, 0
    try:
        result = subprocess.run(
            [
                FFPROBE_PATH,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                file_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        value = (result.stdout or "").strip()
        if "x" in value:
            width_text, height_text = value.split("x", 1)
            return int(width_text or 0), int(height_text or 0)
    except Exception as error:
        log_status(f"Dimension read fail: {error}")
    return 0, 0


def get_video_info(file_path):
    ffprobe_cmd = FFPROBE_PATH if os.path.exists(FFPROBE_PATH) else shutil.which("ffprobe")
    if not ffprobe_cmd:
        ffprobe_cmd = None
    if ffprobe_cmd:
        try:
            result = subprocess.run(
                [
                    ffprobe_cmd,
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,pix_fmt,width,height,duration",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    file_path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if result.returncode != 0:
                raise RuntimeError((result.stderr or "").strip() or "ffprobe fail")

            data = json.loads(result.stdout or "{}")
            duration_value = 0
            format_duration = ((data.get("format") or {}).get("duration") or "").strip()
            if format_duration:
                try:
                    duration_value = int(float(format_duration))
                except Exception:
                    duration_value = 0

            audio_codec = ""
            for stream in data.get("streams", []):
                codec_type = (stream.get("codec_type") or "").strip().lower()
                if codec_type == "audio" and not audio_codec:
                    audio_codec = (stream.get("codec_name") or "").strip().lower()
                    continue

                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
                if width > 0 and height > 0:
                    stream_duration = stream.get("duration")
                    if not duration_value and stream_duration:
                        try:
                            duration_value = int(float(stream_duration))
                        except Exception:
                            duration_value = 0
                    return {
                        "width": width,
                        "height": height,
                        "duration": max(0, duration_value),
                        "video_codec": (stream.get("codec_name") or "").strip().lower(),
                        "pixel_format": (stream.get("pix_fmt") or "").strip().lower(),
                        "audio_codec": audio_codec,
                    }
        except Exception as error:
            log_status(f"Video metadata read fail: {error}")

    if not os.path.exists(FFMPEG_PATH):
        return None
    try:
        result = subprocess.run(
            [FFMPEG_PATH, "-i", file_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        probe_text = (result.stderr or "") + "\n" + (result.stdout or "")
        duration_value = 0
        duration_match = re.search(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)", probe_text, re.IGNORECASE)
        if duration_match:
            hours, minutes, seconds = duration_match.groups()
            duration_value = int(hours) * 3600 + int(minutes) * 60 + int(float(seconds))

        audio_codec = ""
        audio_match = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", probe_text, re.IGNORECASE)
        if audio_match:
            audio_codec = audio_match.group(1).strip().lower()

        video_match = re.search(
            r"Video:\s*([a-zA-Z0-9_]+).*?,\s*([a-zA-Z0-9_]+)(?:\([^)]+\))?.*?,\s*(\d{2,5})x(\d{2,5})",
            probe_text,
            re.IGNORECASE | re.DOTALL,
        )
        if video_match:
            video_codec, pixel_format, width_text, height_text = video_match.groups()
            return {
                "width": int(width_text or 0),
                "height": int(height_text or 0),
                "duration": max(0, duration_value),
                "video_codec": (video_codec or "").strip().lower(),
                "pixel_format": (pixel_format or "").strip().lower(),
                "audio_codec": audio_codec,
            }
    except Exception as error:
        log_status(f"FFmpeg fallback metadata read fail: {error}")
    return None


def needs_telegram_desktop_safe_reencode(file_path, video_info=None):
    info = video_info or get_video_info(file_path) or {}
    ext = os.path.splitext(file_path)[1].lower()

    if ext != ".mp4":
        return True, f"container {ext or 'unknown'}"

    video_codec = (info.get("video_codec") or "").lower()
    pixel_format = (info.get("pixel_format") or "").lower()
    audio_codec = (info.get("audio_codec") or "").lower()
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)

    if video_codec != "h264":
        return True, f"video codec {video_codec or 'unknown'}"
    if pixel_format not in {"yuv420p", "yuvj420p"}:
        return True, f"pixel format {pixel_format or 'unknown'}"
    if audio_codec and audio_codec != "aac":
        return True, f"audio codec {audio_codec}"
    if width and width % 2:
        return True, f"odd width {width}"
    if height and height % 2:
        return True, f"odd height {height}"

    return False, ""


def create_video_thumbnail(file_path, video_info=None):
    if not os.path.exists(FFMPEG_PATH):
        return None
    abs_path = os.path.abspath(file_path)
    job_root = os.path.abspath(JOB_ROOT)
    if abs_path.startswith(job_root + os.sep):
        job_dir = get_job_dir_for_path(file_path)
    else:
        job_dir = create_job_folder(os.path.basename(file_path))
    thumb_path = ensure_unique_path(os.path.join(job_dir, "__thumb.jpg"))
    info = video_info or get_video_info(file_path) or {}
    duration_seconds = max(0, int(info.get("duration") or 0))
    seek_seconds = 10 if duration_seconds >= 20 else 3
    if duration_seconds:
        seek_seconds = max(3, min(seek_seconds, max(3, duration_seconds // 4)))
    seek_text = f"00:00:{seek_seconds:02d}"
    thumbnail_attempts = [
        (320, "4"),
        (320, "6"),
        (240, "8"),
        (200, "10"),
    ]
    try:
        for max_width, quality in thumbnail_attempts:
            delete_file_if_exists(thumb_path)
            subprocess.run(
                [
                    FFMPEG_PATH,
                    "-y",
                    "-ss",
                    seek_text,
                    "-i",
                    file_path,
                    "-frames:v",
                    "1",
                    "-vf",
                    f"thumbnail=120,scale='min({max_width},iw)':-2",
                    "-q:v",
                    quality,
                    thumb_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=90,
                check=True,
            )
            if os.path.exists(thumb_path):
                thumb_size = os.path.getsize(thumb_path)
                if 0 < thumb_size <= 200 * 1024:
                    return thumb_path
    except Exception as error:
        log_status(f"Thumbnail create fail: {error}")
    delete_file_if_exists(thumb_path)
    return None


def build_desktop_safe_upload_path(file_path):
    source_name = os.path.basename(file_path)
    if os.path.abspath(file_path).startswith(os.path.abspath(JOB_ROOT) + os.sep):
        job_dir = get_job_dir_for_path(file_path)
    else:
        job_dir = create_job_folder(source_name)
    safe_name = build_copied_name(file_path, "desktop_safe")
    return ensure_unique_path(os.path.join(job_dir, safe_name))


def ensure_telegram_desktop_safe_upload(file_path):
    video_info = get_video_info(file_path) or {}
    needs_reencode, reason = needs_telegram_desktop_safe_reencode(file_path, video_info=video_info)
    if not needs_reencode:
        return file_path, []

    output_file = build_desktop_safe_upload_path(file_path)
    duration = max(1, int(video_info.get("duration") or round(get_video_duration(file_path)) or 1))
    safe_send_message(
        f"⚙️ <b>Desktop Telegram compatibility fix</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nকারণ: <b>{escape_html(reason)}</b>\nএখন desktop-safe re-encode হচ্ছে...",
        parse_mode="HTML",
    )
    run_ffmpeg_with_progress(
        build_convert_command(file_path, output_file, video_copy=False),
        "Desktop-safe upload encode",
        duration,
        output_file=output_file,
    )
    return output_file, [output_file]


def run_ffmpeg_with_progress(command_args, progress_title, total_duration, output_file=None):
    progress_message = safe_send_message(f"⚙️ <b>{escape_html(progress_title)}</b>\nপ্রগ্রেস: 0%", parse_mode="HTML")
    progress_message_id = progress_message.message_id if progress_message else None

    process = subprocess.Popen(command_args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    last_percent = -1
    stderr_tail = []

    while True:
        line = process.stderr.readline()
        if line:
            stderr_tail.append(line.rstrip())
            stderr_tail = stderr_tail[-50:]
            if total_duration > 0:
                match = re.search(r"time=(\d{2}):(\d{2}):(\d{2}\.\d{2})", line)
                if match:
                    hours, minutes, seconds = match.groups()
                    current_seconds = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                    percent = min(100, int((current_seconds / total_duration) * 100))
                    if percent >= last_percent + 5:
                        last_percent = percent
                        safe_edit_message(progress_message_id, f"⚙️ <b>{escape_html(progress_title)}</b>\nপ্রগ্রেস: {percent}%", parse_mode="HTML")
        if not line and process.poll() is not None:
            break

    return_code = process.wait()
    stderr_text = "\n".join(stderr_tail)
    if return_code != 0:
        if output_file and os.path.exists(output_file):
            delete_file_if_exists(output_file)
        if "No space left on device" in stderr_text:
            raise RuntimeError("Drive full হয়ে গেছে। Download/output drive-এ জায়গা খালি করতে হবে।")
        raise RuntimeError(stderr_text or f"{progress_title} fail hoyeche")

    safe_edit_message(progress_message_id, f"✅ <b>{escape_html(progress_title)}</b>\nপ্রগ্রেস: 100%", parse_mode="HTML")


def build_convert_command(input_file, output_file, start_offset=None, length=None, video_copy=True):
    command = [FFMPEG_PATH]
    if start_offset:
        command.extend(["-ss", start_offset])
    command.extend(["-i", input_file])
    if length:
        command.extend(["-t", length])
    command.extend(["-map", "0:v:0", "-map", "0:a:0?"])
    # Keep mp4.bat fast-copy behavior when the source is already desktop-safe.
    if video_copy:
        command.extend(["-c:v", "copy"])
    else:
        command.extend(
            [
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-profile:v",
                "high",
                "-level:v",
                "4.1",
                "-pix_fmt",
                "yuv420p",
                "-tag:v",
                "avc1",
                "-g",
                "48",
                "-keyint_min",
                "48",
                "-sc_threshold",
                "0",
            ]
        )
    command.extend(
        [
            "-c:a",
            FAST_COPY_AUDIO_CODEC,
            "-b:a",
            FAST_COPY_AUDIO_BITRATE,
            "-ac",
            FAST_COPY_AUDIO_CHANNELS,
            "-movflags",
            FAST_COPY_MOVFLAGS,
            output_file,
            "-y",
        ]
    )
    return command


def convert_segment(input_file, output_file, progress_title, total_duration, start_offset=None, length=None, prefer_video_copy=True):
    try:
        run_ffmpeg_with_progress(
            build_convert_command(input_file, output_file, start_offset=start_offset, length=length, video_copy=prefer_video_copy),
            progress_title,
            total_duration,
            output_file=output_file,
        )
    except RuntimeError as primary_error:
        if "Drive full" in str(primary_error):
            raise
        safe_send_message(f"⚠️ <b>{escape_html(progress_title)}</b>\ndirect convert fail হয়েছে, fallback re-encode চলছে...", parse_mode="HTML")
        run_ffmpeg_with_progress(build_convert_command(input_file, output_file, start_offset=start_offset, length=length, video_copy=False), f"{progress_title} (fallback)", total_duration, output_file=output_file)


def convert_with_mp4_bat_rules(input_file):
    duration = get_video_duration(input_file)
    video_info = get_video_info(input_file) or {}
    needs_reencode, reencode_reason = needs_telegram_desktop_safe_reencode(input_file, video_info=video_info)
    safe_send_message(f"🎬 <b>ভিডিও প্রসেসিং শুরু:</b>\nদৈর্ঘ্য: {int(duration // 60)} মিনিট।", parse_mode="HTML")
    output_file = build_output_name(input_file, "_Fixed")
    if needs_reencode:
        safe_send_message(
            f"⚙️ <b>Desktop compatibility re-encode</b>\nকারণ: <b>{escape_html(reencode_reason)}</b>\nmp4.bat fast-copy rule ekhane rakha jacche na, tai full desktop-safe re-encode hobe...",
            parse_mode="HTML",
        )
    else:
        safe_send_message("⚡ <b>mp4.bat fast rule active</b>\nVideo copy + AAC 192k + stereo + faststart use hobe. Tarpor size dekhe single ba part decide hobe...", parse_mode="HTML")
    convert_segment(input_file, output_file, "কনভার্ট চলছে", duration, prefer_video_copy=not needs_reencode)
    outputs = split_converted_file_by_size(output_file, input_file, duration)
    if len(outputs) == 1:
        safe_send_message(
            f"✅ <b>Single file ready</b>\nসাইজ: {format_size(os.path.getsize(outputs[0]))}\n২ GB-এর নিচে, তাই part লাগেনি।",
            parse_mode="HTML",
        )
    else:
        safe_send_message(
            f"✅ <b>Part ready</b>\nমোট part: {len(outputs)}\nTarget size per part: {format_size(MAX_SINGLE_UPLOAD_BYTES)}",
            parse_mode="HTML",
        )
    return outputs


def resolve_page_link(page, raw_link):
    if not raw_link:
        return None
    raw_link = raw_link.strip()
    if not raw_link or raw_link.lower().startswith("javascript:"):
        return None
    return urljoin(page.url, raw_link)


def find_link_by_labels(page, labels, extra_selectors=None, timeout_ms=20000):
    deadline = time.time() + (timeout_ms / 1000)
    selector_candidates = list(extra_selectors or [])
    for label in labels:
        selector_candidates.extend(
            [
                f"a:has-text('{label}')",
                f"button:has-text('{label}')",
                f"[role='link']:has-text('{label}')",
            ]
        )

    while time.time() < deadline:
        for selector in selector_candidates:
            locator = page.locator(selector)
            try:
                count = min(locator.count(), 5)
            except Exception:
                count = 0
            for index in range(count):
                element = locator.nth(index)
                try:
                    raw_link = element.evaluate(
                        """(el) => el.getAttribute('href')
                        || el.href
                        || el.getAttribute('data-href')
                        || el.getAttribute('data-url')
                        || el.getAttribute('data-link')
                        || ''"""
                    )
                except Exception:
                    raw_link = None
                full_link = resolve_page_link(page, raw_link)
                if full_link:
                    return full_link

        try:
            fallback_link = page.evaluate(
                """(labels) => {
                    const nodes = Array.from(document.querySelectorAll('a, button, [role="link"]'));
                    for (const node of nodes) {
                        const text = (node.innerText || node.textContent || '').trim().toLowerCase();
                        if (!labels.some(label => text.includes(label.toLowerCase()))) {
                            continue;
                        }
                        const link = node.getAttribute('href')
                            || node.href
                            || node.getAttribute('data-href')
                            || node.getAttribute('data-url')
                            || node.getAttribute('data-link')
                            || '';
                        if (link) {
                            return link;
                        }
                    }
                    return '';
                }""",
                labels,
            )
        except Exception:
            fallback_link = None

        full_link = resolve_page_link(page, fallback_link)
        if full_link:
            return full_link

        page.wait_for_timeout(1500)

    return None


def open_movie_post_with_fallback(page, movie_url):
    try:
        page.goto(movie_url, wait_until="domcontentloaded", timeout=60000)
        return
    except Exception as error:
        if "ERR_TOO_MANY_REDIRECTS" not in str(error):
            raise
        page.goto(movie_url, wait_until="commit", timeout=60000)
        page.wait_for_timeout(5000)


def download_movie_file(movie_url):
    log_status(f"Automation shuru: {movie_url}")
    safe_send_message("🌐 লিঙ্ক এনালাইসিস শুরু হয়েছে...")
    with sync_playwright() as playwright:
        browser = None
        try:
            browser = playwright.chromium.launch(headless=False, channel="chrome")
            context = browser.new_context()
            page = context.new_page()
            open_movie_post_with_fallback(page, movie_url)

            step_720 = find_link_by_labels(page, ["720p"], timeout_ms=20000)
            if not step_720:
                raise RuntimeError("৭২০পি link/button পাওয়া যায়নি")
            page.goto(step_720, wait_until="domcontentloaded", timeout=60000)

            page.wait_for_timeout(3000)
            one_click_link = find_link_by_labels(page, ["ONE CLICK DOWNLOAD", "One Click Download"], timeout_ms=20000)
            if not one_click_link:
                raise RuntimeError("'ONE CLICK DOWNLOAD' link পাওয়া যায়নি")
            page.goto(one_click_link, wait_until="domcontentloaded", timeout=60000)

            page.wait_for_timeout(3500)
            open_direct_link = find_link_by_labels(
                page,
                ["Open Direct Download Link", "Open Direct Download", "Open Direct"],
                extra_selectors=["a#download"],
                timeout_ms=25000,
            )
            if not open_direct_link:
                raise RuntimeError("'Open Direct' link পাওয়া যায়নি")
            page.goto(open_direct_link, wait_until="domcontentloaded", timeout=60000)

            page.wait_for_timeout(4000)
            direct_link = find_link_by_labels(
                page,
                ["Download [Fast Cloud]", "Fast Cloud", "Fast Download"],
                extra_selectors=["a.btn-cloud"],
                timeout_ms=25000,
            )
            if not direct_link:
                raise RuntimeError("ডাইরেক্ট download link পাওয়া যায়নি")

            safe_send_message("🔗 ডাইরেক্ট লিঙ্ক রেডি! ডাউনলোড শুরু হচ্ছে...")

            with page.expect_download(timeout=0) as download_info:
                page.evaluate("(url) => window.location.href = url", direct_link)

            download = download_info.value
            job_dir = create_job_folder(download.suggested_filename)
            copied_name = build_copied_name(download.suggested_filename, "download")
            file_path = ensure_unique_path(os.path.join(job_dir, copied_name))
            download.save_as(file_path)
            append_job_summary(
                job_dir,
                [
                    f"Movie URL: {movie_url}",
                    f"Direct link: {direct_link}",
                    f"Downloaded file: {file_path}",
                ],
            )

            safe_send_message(
                f"✅ ডাউনলোড শেষ。\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nসাইজ: {format_size(os.path.getsize(file_path))}\nসেভ: <code>{escape_html(file_path)}</code>\nজব ফোল্ডার: <code>{escape_html(job_dir)}</code>",
                parse_mode="HTML",
            )
            return file_path
        finally:
            if browser:
                browser.close()


def make_upload_caption(source_label, multiple_parts, index):
    pieces = []
    if source_label:
        pieces.append(source_label)
    pieces.append(UPLOAD_CAPTION)
    if multiple_parts:
        pieces.append(f"Part {index}")
    return " - ".join(pieces)


def upload_file_via_local_bot_api(file_path, caption, hwnd=None, require_report_confirmation=None):
    ensure_local_bot_api_ready()
    if not os.path.exists(file_path):
        raise RuntimeError(f"Upload file paoya jayni: {file_path}")

    upload_file_path = os.path.abspath(file_path)
    local_video_path = Path(upload_file_path).resolve().as_uri()
    video_info = get_video_info(upload_file_path) or {}
    video_duration = max(0, int(video_info.get("duration") or round(get_video_duration(upload_file_path))))
    video_width = max(0, int(video_info.get("width") or 0))
    video_height = max(0, int(video_info.get("height") or 0))
    thumb_path = create_video_thumbnail(upload_file_path, video_info=video_info)
    total_size = os.path.getsize(upload_file_path)
    last_error = None

    try:
        for attempt in range(1, BROWSER_UPLOAD_ATTEMPTS + 1):
            stage = "send-video"
            progress_message_id = None
            try:
                progress_message = safe_send_message(
                    f"📤 <b>Local Bot API upload start</b>\nFile: <b>{escape_html(os.path.basename(file_path))}</b>\nSize: {format_size(total_size)}\nTry: {attempt}/{BROWSER_UPLOAD_ATTEMPTS}\nProgress: 0%\nUpload: 0 B / {format_size(total_size)}",
                    parse_mode="HTML",
                )
                progress_message_id = getattr(progress_message, "message_id", None)

                if progress_message_id:
                    thumb_state = "ready" if thumb_path and os.path.exists(thumb_path) else "unavailable"
                    safe_edit_message(
                        progress_message_id,
                        f"📤 <b>Local Bot API upload start</b>\nFile: <b>{escape_html(os.path.basename(file_path))}</b>\nSize: {format_size(total_size)}\nTry: {attempt}/{BROWSER_UPLOAD_ATTEMPTS}\nProgress: 5%\nUpload: local-path sendVideo started\nThumbnail: {thumb_state}",
                        parse_mode="HTML",
                    )

                data_payload = {
                    "chat_id": str(REPORT_CHANNEL),
                    "caption": caption,
                    "supports_streaming": "true",
                    "video": local_video_path,
                }
                if video_duration > 0:
                    data_payload["duration"] = str(video_duration)
                if video_width > 0:
                    data_payload["width"] = str(video_width)
                if video_height > 0:
                    data_payload["height"] = str(video_height)
                files_payload = {}
                thumb_stream = None
                cover_stream = None
                try:
                    if thumb_path and os.path.exists(thumb_path):
                        data_payload["thumbnail"] = "attach://thumb_file"
                        data_payload["cover"] = "attach://cover_file"
                        thumb_stream = open(thumb_path, "rb")
                        cover_stream = open(thumb_path, "rb")
                        files_payload["thumb_file"] = (os.path.basename(thumb_path), thumb_stream, "image/jpeg")
                        files_payload["cover_file"] = (os.path.basename(thumb_path), cover_stream, "image/jpeg")

                    response = telegram_session.post(
                        f"{LOCAL_BOT_API_BASE}/bot{BOT_TOKEN}/sendVideo",
                        data=data_payload,
                        files=files_payload or None,
                        timeout=(60, 3600),
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if not payload.get("ok"):
                        raise RuntimeError(payload.get("description") or "Local Bot API response fail")
                    result = payload.get("result") or {}
                    message_id = result.get("message_id")
                finally:
                    if thumb_stream is not None:
                        thumb_stream.close()
                    if cover_stream is not None:
                        cover_stream.close()

                if progress_message_id:
                    safe_edit_message(
                        progress_message_id,
                        f"📤 <b>Local Bot API upload start</b>\nFile: <b>{escape_html(os.path.basename(file_path))}</b>\nSize: {format_size(total_size)}\nTry: {attempt}/{BROWSER_UPLOAD_ATTEMPTS}\nProgress: 100%\nUpload: {format_size(total_size)} / {format_size(total_size)}",
                        parse_mode="HTML",
                    )

                if not message_id:
                    raise RuntimeError("sendVideo response e message_id paoya jayni")

                video_payload = result.get("video") or {}
                response_duration = int(video_payload.get("duration") or video_duration or 0)
                response_width = int(video_payload.get("width") or video_width or 0)
                response_height = int(video_payload.get("height") or video_height or 0)
                thumbnail_present = "Yes" if video_payload.get("thumbnail") else "No"
                mime_type = (video_payload.get("mime_type") or "").strip() or "unknown"
                message_link = build_telegram_message_link(REPORT_CHANNEL, message_id)
                bot_start_link = build_universal_start_link(message_link=message_link, mid_value=message_id)
                job_dir = get_job_dir_for_path(file_path)
                append_job_summary(
                    job_dir,
                    [
                        f"Uploaded via local bot api: {file_path}",
                        f"Caption: {caption}",
                        f"Thumbnail file: {thumb_path or 'Unavailable'}",
                        f"Telegram video meta: {response_width}x{response_height}, duration={response_duration}s, thumbnail={thumbnail_present}, mime={mime_type}",
                        f"Message link: {message_link or 'Unavailable'}",
                        f"Bot start link: {bot_start_link or 'Unavailable'}",
                    ],
                )

                safe_send_message(
                    f"✅ <b>Local Bot API video post hoyeche</b>\nCaption: <b>{escape_html(caption)}</b>\nFile: <b>{escape_html(os.path.basename(file_path))}</b>\nTelegram meta: <b>{response_width}x{response_height}</b>, duration <b>{response_duration}s</b>, thumbnail <b>{thumbnail_present}</b>\nMessage link: <a href=\"{escape_html(message_link or '')}\">{escape_html(message_link or 'Unavailable')}</a>",
                    parse_mode="HTML",
                )
                if bot_start_link:
                    safe_send_message(
                        f"<b>Bot start link ready</b>" + chr(10) + f"Caption: <b>{escape_html(caption)}</b>" + chr(10) + f"Start link: <a href=\"{escape_html(bot_start_link)}\">{escape_html(bot_start_link)}</a>",
                        parse_mode="HTML",
                    )
                return None, bool(message_link)
            except Exception as error:
                last_error = f"{stage}: {error}"
                if attempt < BROWSER_UPLOAD_ATTEMPTS:
                    safe_send_message(
                        f"⚠️ <b>Local Bot API upload retry hocche</b>\nKarone: <b>{escape_html(last_error)}</b>\nNext try: {attempt + 1}/{BROWSER_UPLOAD_ATTEMPTS}",
                        parse_mode="HTML",
                    )
                    time.sleep(5)
                else:
                    break

        raise RuntimeError(f"Local Bot API upload fail: {last_error}")
    finally:
        if thumb_path and os.path.exists(thumb_path):
            delete_file_if_exists(thumb_path)


def upload_file(file_path, caption, hwnd=None, require_report_confirmation=None):
    return upload_file_via_local_bot_api(
        file_path,
        caption,
        hwnd=hwnd,
        require_report_confirmation=require_report_confirmation,
    )

    prefer_local = UPLOAD_MODE == "local"
    if not prefer_local:
        try:
            return upload_file_via_browser_playwright(
                file_path,
                caption,
                hwnd=hwnd,
                require_report_confirmation=require_report_confirmation,
            )
        except Exception as browser_error:
            if not LOCAL_BOT_API_BASE:
                raise
            safe_send_message(
                f"⚠️ <b>Browser upload fail</b>\nকারণ: <b>{escape_html(browser_error)}</b>\nLocal Bot API fallback শুরু হচ্ছে...",
                parse_mode="HTML",
            )

    if LOCAL_BOT_API_BASE:
        try:
            return upload_file_via_local_bot_api(
                file_path,
                caption,
                hwnd=hwnd,
                require_report_confirmation=require_report_confirmation,
            )
        except Exception as local_error:
            if prefer_local:
                if STRICT_LOCAL_UPLOAD:
                    raise
                safe_send_message(
                    f"⚠️ <b>Local Bot API upload fail</b>\nকারণ: <b>{escape_html(local_error)}</b>\nBrowser fallback শুরু হচ্ছে...",
                    parse_mode="HTML",
                )
                return upload_file_via_browser_playwright(
                    file_path,
                    caption,
                    hwnd=hwnd,
                    require_report_confirmation=require_report_confirmation,
                )
            raise

    raise RuntimeError("Uploader available na")


def upload_file_via_browser(file_path, caption, hwnd=None, require_report_confirmation=None):
    return upload_file(
        file_path,
        caption,
        hwnd=hwnd,
        require_report_confirmation=require_report_confirmation,
    )

    ensure_desktop_automation_ready()
    if not os.path.exists(file_path):
        raise RuntimeError(f"Upload file paoya jayni: {file_path}")

    last_error = None
    current_hwnd = hwnd
    if require_report_confirmation is None:
        require_report_confirmation = USE_REPORT_UPLOAD_CONFIRMATION

    for attempt in range(1, BROWSER_UPLOAD_ATTEMPTS + 1):
        pending = None
        stage = "target-open"
        try:
            current_hwnd = ensure_upload_channel_window(current_hwnd)

            safe_send_message(
                f"📤 <b>ব্রাউজার আপলোড শুরু:</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nসাইজ: {format_size(os.path.getsize(file_path))}\nচেষ্টা: {attempt}/{BROWSER_UPLOAD_ATTEMPTS}",
                parse_mode="HTML",
            )

            stage = "editor-focus"
            stage = "attach-open"
            attach_video_via_dialog(current_hwnd, file_path)

            pending = register_pending_upload(caption, os.path.basename(file_path)) if require_report_confirmation else None

            stage = "caption-send"
            fill_caption_and_send(current_hwnd, caption)

            stage = "confirm-wait"
            if pending is not None:
                wait_seconds = upload_confirm_wait_seconds(file_path)
                if wait_for_upload_confirmation(pending, timeout_seconds=wait_seconds) is None:
                    raise RuntimeError(f"Telegram upload confirm পাওয়া যায়নি ({wait_seconds}s wait)")
                confirmed = True
            else:
                time.sleep(browser_upload_wait_seconds(file_path))
                confirmed = False

            if confirmed:
                safe_send_message(
                    f"✅ <b>ব্রাউজার দিয়ে পোস্ট হয়েছে</b>\nক্যাপশন: <b>{escape_html(caption)}</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>",
                    parse_mode="HTML",
                )
            else:
                safe_send_message(
                    f"ℹ️ <b>ব্রাউজারে send দেয়া হয়েছে</b>\nক্যাপশন: <b>{escape_html(caption)}</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nস্ট্যাটাস: actual confirm direct mode-এ check হয়নি",
                    parse_mode="HTML",
                )
            return current_hwnd, confirmed
        except Exception as error:
            last_error = f"{stage}: {error}"
            if pending is not None:
                unregister_pending_upload(pending)
            if attempt < BROWSER_UPLOAD_ATTEMPTS:
                safe_send_message(
                    f"⚠️ <b>আপলোড retry হচ্ছে</b>\nকারণ: <b>{escape_html(last_error)}</b>\nপরের চেষ্টা: {attempt + 1}/{BROWSER_UPLOAD_ATTEMPTS}",
                    parse_mode="HTML",
                )
                current_hwnd = None
                time.sleep(5)
            else:
                break

    raise RuntimeError(f"Browser upload fail: {last_error}")


def upload_file_via_browser_playwright(file_path, caption, hwnd=None, require_report_confirmation=None):
    ensure_desktop_automation_ready()
    if not os.path.exists(file_path):
        raise RuntimeError(f"Upload file paoya jayni: {file_path}")

    last_error = None

    for attempt in range(1, BROWSER_UPLOAD_ATTEMPTS + 1):
        browser_context = None
        stage = "target-open"
        try:
            safe_send_message(
                f"📤 <b>ব্রাউজার আপলোড শুরু:</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nসাইজ: {format_size(os.path.getsize(file_path))}\nচেষ্টা: {attempt}/{BROWSER_UPLOAD_ATTEMPTS}",
                parse_mode="HTML",
            )

            with sync_playwright() as playwright:
                browser_context = playwright.chromium.launch_persistent_context(PLAYWRIGHT_PROFILE_DIR, channel="chrome", headless=False)
                page = browser_context.pages[0] if browser_context.pages else browser_context.new_page()

                stage = "target-open"
                open_exact_telegram_chat(page)

                stage = "popup-reset"
                close_active_popup_if_needed(page)

                existing_mids = {
                    bubble.get("mid")
                    for bubble in snapshot_chat_bubbles(page)
                    if bubble.get("mid")
                }

                stage = "attach-open"
                upload_file_via_playwright(page, file_path, caption)

                stage = "message-detect"
                uploaded_bubble = wait_for_uploaded_message(
                    page,
                    caption,
                    existing_mids,
                    timeout_seconds=upload_confirm_wait_seconds(file_path),
                )
                if not uploaded_bubble:
                    raise RuntimeError("Uploaded video bubble/message-link paoya jayni")

                stage = "upload-settle"
                page.wait_for_timeout(post_link_settle_wait_seconds(file_path) * 1000)

            message_link = uploaded_bubble.get("message_link")
            bot_start_link = uploaded_bubble.get("bot_start_link")
            job_dir = get_job_dir_for_path(file_path)
            append_job_summary(
                job_dir,
                [
                    f"Uploaded file: {file_path}",
                    f"Caption: {caption}",
                    f"Message link: {message_link or 'Unavailable'}",
                    f"Bot start link: {bot_start_link or 'Unavailable'}",
                ],
            )

            safe_send_message(
                f"✅ <b>ব্রাউজার দিয়ে video post হয়েছে</b>\nক্যাপশন: <b>{escape_html(caption)}</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nমেসেজ লিংক: <a href=\"{escape_html(message_link or '')}\">{escape_html(message_link or 'Unavailable')}</a>",
                parse_mode="HTML",
            )
            if bot_start_link:
                safe_send_message(
                    f"<b>Bot start link ready</b>" + chr(10) + f"Caption: <b>{escape_html(caption)}</b>" + chr(10) + f"Start link: <a href=\"{escape_html(bot_start_link)}\">{escape_html(bot_start_link)}</a>",
                    parse_mode="HTML",
                )
            return None, bool(message_link)
        except Exception as error:
            last_error = f"{stage}: {error}"
            try:
                if browser_context is not None:
                    browser_context.close()
            except Exception:
                pass
            if attempt < BROWSER_UPLOAD_ATTEMPTS:
                safe_send_message(
                    f"⚠️ <b>আপলোড retry হচ্ছে</b>\nকারণ: <b>{escape_html(last_error)}</b>\nপরের চেষ্টা: {attempt + 1}/{BROWSER_UPLOAD_ATTEMPTS}",
                    parse_mode="HTML",
                )
                time.sleep(5)
            else:
                break

    raise RuntimeError(f"Browser upload fail: {last_error}")


def upload_outputs(converted_files, source_label=None, hwnd=None):
    if not converted_files:
        raise RuntimeError("Upload korar moto converted file nei")
    safe_send_message("📤 <b>কনভার্ট শেষ! এখন upload হচ্ছে...</b>", parse_mode="HTML")
    multiple_parts = len(converted_files) > 1
    all_confirmed = True
    for index, file_path in enumerate(converted_files, start=1):
        caption = make_upload_caption(source_label, multiple_parts, index)
        hwnd, confirmed = upload_file(file_path, caption, hwnd=hwnd)
        all_confirmed = all_confirmed and confirmed
    return hwnd, all_confirmed


def process_batch(source_files, batch_info, final_label):
    hwnd = None
    failures = []
    multiple_sources = len(source_files) > 1
    job_dir = batch_info.get("job_dir")

    for index, source_file in enumerate(source_files, start=1):
        display_label = build_episode_display_label(source_file)
        if multiple_sources:
            safe_send_message(f"🎞️ <b>Batch item {index}/{len(source_files)}</b>\nনাম: <b>{escape_html(display_label)}</b>\nফাইল: <b>{escape_html(os.path.basename(source_file))}</b>", parse_mode="HTML")

        try:
            converted_files = convert_with_mp4_bat_rules(source_file)
            hwnd, confirmed = upload_outputs(converted_files, source_label=display_label, hwnd=hwnd)
            if confirmed:
                deleted_paths = cleanup_uploaded_files(source_file, converted_files)
                if deleted_paths:
                    safe_send_message(
                        f"🧹 <b>{escape_html(display_label)}</b>\nconfirm পাওয়া গেছে, {len(deleted_paths)} ta local file clean করা হয়েছে।",
                        parse_mode="HTML",
                    )
            else:
                safe_send_message(f"⚠️ <b>{escape_html(display_label)}</b>\nactual confirm পাওয়া যায়নি, তাই local file delete করা হয়নি।", parse_mode="HTML")
        except Exception as error:
            failures.append((display_label, str(error)))
            safe_send_message(f"❌ <b>{escape_html(display_label)}</b>\nকারণ: {escape_html(error)}", parse_mode="HTML")

    if not failures:
        deleted_paths = cleanup_uploaded_files(None, [], zip_file=batch_info.get("zip_file"), extract_dir=batch_info.get("extract_dir"), batch_complete=True)
        safe_send_message(f"<b>{escape_html(final_label)}</b>" + chr(10) + "Shob step shesh.", parse_mode="HTML")
        if deleted_paths:
            safe_send_message(
                f"🧹 <b>Job cleanup শেষ</b>\n{len(deleted_paths)} ta related local item delete করা হয়েছে।",
                parse_mode="HTML",
            )
        if job_dir:
            if not cleanup_job_dir_if_possible(job_dir):
                append_job_summary(job_dir, [f"Final status: {final_label}"])
                safe_send_message(f"<b>Job folder</b>" + chr(10) + f"<code>{escape_html(job_dir)}</code>", parse_mode="HTML")
        return True

    safe_send_message(f"<b>{escape_html(final_label)}</b>" + chr(10) + f"{len(failures)} ta item fail koreche. Failed file local-e rakha hoyeche.", parse_mode="HTML")
    if job_dir:
        append_job_summary(job_dir, [f"Final status: {final_label}", f"Failures: {len(failures)}"])
        safe_send_message(f"<b>Job folder</b>" + chr(10) + f"<code>{escape_html(job_dir)}</code>", parse_mode="HTML")
    return False
def process_local_file(input_file):
    if not os.path.exists(input_file):
        raise RuntimeError(f"File paoya jayni: {input_file}")

    safe_send_message(f"📁 <b>লোকাল ফাইল ধরা হয়েছে</b>\nফাইল: <b>{escape_html(os.path.basename(input_file))}</b>\nসাইজ: {format_size(os.path.getsize(input_file))}", parse_mode="HTML")
    staged_file, job_dir = stage_file_copy(input_file, source_hint=os.path.basename(input_file), copy_tag="source")
    append_job_summary(
        job_dir,
        [
            f"Original file: {input_file}",
            f"Working copy: {staged_file}",
        ],
    )
    safe_send_message(
        f"<b>Local file working copy ready</b>" + chr(10) + f"Original: <b>{escape_html(os.path.basename(input_file))}</b>" + chr(10) + f"Copy: <b>{escape_html(os.path.basename(staged_file))}</b>" + chr(10) + f"Size: {format_size(os.path.getsize(input_file))}",
        parse_mode="HTML",
    )
    source_files, batch_info = prepare_source_files(staged_file)
    batch_info["job_dir"] = job_dir
    batch_ok = process_batch(source_files, batch_info, "লোকাল ফাইল flow শেষ")
    if batch_ok:
        deleted_original_paths = []
        for candidate in collect_related_folder_media_files(input_file):
            if delete_file_if_exists(candidate):
                deleted_original_paths.append(candidate)
        if deleted_original_paths:
            safe_send_message(
                f"🧹 <b>Original folder media delete হয়েছে</b>\nমোট delete: {len(deleted_original_paths)} ta\nফোল্ডার: <code>{escape_html(os.path.dirname(input_file))}</code>",
                parse_mode="HTML",
            )


def process_local_folder(input_dir):
    if not os.path.isdir(input_dir):
        raise RuntimeError(f"Folder paoya jayni: {input_dir}")

    media_files = collect_media_files(input_dir)
    if not media_files:
        raise RuntimeError(f"Folder-er vitore supported video file nei: {input_dir}")

    safe_send_message(
        f"📁 <b>Local folder batch mode</b>\nফোল্ডার: <code>{escape_html(input_dir)}</code>\nমিডিয়া ফাইল: <b>{len(media_files)} ta</b>",
        parse_mode="HTML",
    )
    append_job_summary(
        get_job_dir_for_path(input_dir),
        [
            f"Batch folder: {input_dir}",
            f"Detected media files: {len(media_files)}",
        ],
    )
    process_batch(media_files, {"zip_file": None, "extract_dir": None, "job_dir": input_dir}, "লোকাল ফোল্ডার flow শেষ")


def upload_ready_file(file_path):
    if not os.path.exists(file_path):
        raise RuntimeError(f"Ready file paoya jayni: {file_path}")

    safe_send_message(f"📁 <b>Ready MP4 upload mode</b>\nফাইল: <b>{escape_html(os.path.basename(file_path))}</b>\nসাইজ: {format_size(os.path.getsize(file_path))}", parse_mode="HTML")
    job_dir = create_job_folder(os.path.basename(file_path))
    append_job_summary(
        job_dir,
        [
            f"Ready file original: {file_path}",
            f"Ready file upload: {file_path}",
        ],
    )
    companion_files = []
    upload_path, temp_cleanup_files = ensure_telegram_desktop_safe_upload(file_path)
    if upload_path != file_path:
        append_job_summary(
            job_dir,
            [
                f"Desktop-safe upload file: {upload_path}",
            ],
        )
    _, confirmed = upload_file(
        upload_path,
        make_upload_caption(build_episode_display_label(file_path), False, 1),
        require_report_confirmation=USE_REPORT_UPLOAD_CONFIRMATION,
    )
    if confirmed:
        deleted_paths = cleanup_uploaded_files(upload_path, companion_files + temp_cleanup_files)
        cleanup_job_dir_if_possible(job_dir)
        safe_send_message(
            f"🏁 <b>Ready MP4 upload শেষ</b>\nconfirm পাওয়া গেছে, {len(deleted_paths)} ta related local file delete করা হয়েছে।",
            parse_mode="HTML",
        )
    else:
        safe_send_message("⚠️ <b>Ready MP4 upload mode</b>\nactual confirm পাওয়া যায়নি, তাই mp4/mkv delete করা হয়নি।", parse_mode="HTML")


def run_full_automation(movie_url):
    try:
        file_path = download_movie_file(movie_url)
        source_files, batch_info = prepare_source_files(file_path)
        process_batch(source_files, batch_info, "অটোমেশন সাকসেস")
        return "done"
    except Exception as error:
        log_status(f"Automation error: {error}")
        safe_send_message(f"❌ অটোমেশন এরর: {escape_html(error)}", parse_mode="HTML")
        return "error"


@bot.channel_post_handler(func=lambda message: True)
def main_handler(message):
    if message.chat.id == REPORT_CHANNEL:
        capture_report_upload_confirmation(message)
        return

    if message.chat.id != SOURCE_CHANNEL:
        return

    if message.message_id in PROCESSED_MESSAGES:
        log_status(f"Duplicate message skipped: {message.message_id}")
        return

    PROCESSED_MESSAGES.add(message.message_id)
    movie_url = None

    if message.reply_markup:
        for row in message.reply_markup.to_dict().get("inline_keyboard", []):
            for button in row:
                if "url" in button and "movielinkbd" in button["url"]:
                    movie_url = button["url"]
                    break
            if movie_url:
                break

    if not movie_url:
        found = re.findall(r"(https?://[^\s]*movielinkbd[^\s]*)", (message.text or message.caption or ""))
        if found:
            movie_url = found[0]

    if not movie_url:
        log_status("movielinkbd URL paoya jayni")
        return

    try:
        bot.copy_message(REPORT_CHANNEL, SOURCE_CHANNEL, message.message_id)
    except Exception as copy_error:
        log_status(f"Source copy failed: {copy_error}")

    run_full_automation(movie_url)


def looks_like_url(value):
    return bool(re.match(r"^https?://", value or "", re.IGNORECASE))


def should_treat_as_ready_mp4(file_path):
    file_name = os.path.basename(file_path).lower()
    return file_name.endswith("_fixed.mp4") or "_part" in file_name


def print_usage():
    print("Usage:")
    print("  python airdw.py")
    print("  python airdw.py \"C:\\path\\video.mkv\"")
    print("  python airdw.py \"C:\\path\\folder\"")
    print("  python airdw.py \"C:\\path\\video_Fixed.mp4\"")
    print("  python airdw.py \"https://example.com/link\"")


def main():
    global USE_REPORT_UPLOAD_CONFIRMATION

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if LOCAL_BOT_API_BASE:
        ensure_local_bot_api_ready()

    source = sys.argv[1] if len(sys.argv) > 1 else None

    if source:
        if source in {"-h", "--help", "/?"}:
            print_usage()
            return

        if looks_like_url(source):
            run_full_automation(source)
            return

        source_path = os.path.abspath(source)
        if not os.path.exists(source_path):
            raise RuntimeError(f"Source paoya jayni: {source_path}")

        if os.path.isdir(source_path):
            process_local_folder(source_path)
            return

        if should_treat_as_ready_mp4(source_path):
            upload_ready_file(source_path)
            return

        process_local_file(source_path)
        return

    acquire_single_instance()
    USE_REPORT_UPLOAD_CONFIRMATION = False
    log_status("Master Bot is Ready")
    log_status(f"Download dir: {DOWNLOAD_DIR}")
    log_status(f"Job root: {JOB_ROOT}")
    log_status(f"Upload mode: {UPLOAD_MODE}")
    if LOCAL_BOT_API_BASE:
        log_status(f"Local Bot API enabled: {LOCAL_BOT_API_BASE}")
    while True:
        try:
            bot.infinity_polling(timeout=10, long_polling_timeout=5)
        except Exception as error:
            log_status(f"Network error in polling, restarting in 5 seconds... {error}")
            time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as runtime_error:
        log_status(str(runtime_error))
        sys.exit(1)
