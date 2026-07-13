import importlib.util
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "air_channel_web_uploader_bot_state.json")
LOCAL_BOT_API_STARTER = os.path.join(BASE_DIR, "local_bot_api", "start_local_bot_api.bat")
CLIENT_PATH = os.environ.get(
    "AIR_WEB_CLIENT_PATH",
    os.path.join(BASE_DIR, "ovoo_air128_client.py"),
).strip()
WATCHLINK_CLIENT_PATH = os.environ.get(
    "AIR_WATCHLINK_CLIENT_PATH",
    os.path.join(BASE_DIR, "air_watchlink_refresher.py"),
).strip()

BOT_TOKEN = os.environ.get(
    "AIR_WEB_BOT_TOKEN",
    "8495906365:AAG5ijFmUslkT12rAPaBse2JeHIcbgOJZNw",
).strip()
BOT_USERNAME = os.environ.get("AIR_WEB_BOT_USERNAME", "airwubot").strip().lstrip("@")
WEBSITE_START_BOT_USERNAME = os.environ.get(
    "AIR_WEB_WEBSITE_START_BOT_USERNAME",
    "universalmoviezonexyzbot",
).strip().lstrip("@")
DEFAULT_BOT_API_BASE = "http://127.0.0.1:8081/bot" if os.path.exists(LOCAL_BOT_API_STARTER) else "https://api.telegram.org/bot"
BOT_API_BASE = os.environ.get("AIR_WEB_BOT_API_BASE", DEFAULT_BOT_API_BASE).strip().rstrip("/")
DEFAULT_EMBED_URL = os.environ.get(
    "AIR_WEB_DEFAULT_EMBED_URL",
    "https://drive.google.com/file/d/1oCdUx4VNPvrAqyq9mEzwLkU7EYJ1h9eE/preview",
).strip()
DEFAULT_SOURCE_TYPE = os.environ.get("AIR_WEB_DEFAULT_SOURCE_TYPE", "embed").strip() or "embed"
DEFAULT_DOWNLOAD_RESOLUTION = os.environ.get("AIR_WEB_DEFAULT_DOWNLOAD_RESOLUTION", "Telegram").strip() or "Telegram"
DEFAULT_FILE_SIZE = os.environ.get("AIR_WEB_DEFAULT_FILE_SIZE", "Unknown").strip() or "Unknown"
DEFAULT_SOURCE_CHAT_IDS_RAW = os.environ.get("AIR_WEB_SOURCE_CHAT_IDS", "-1003506455433").strip()
DEFAULT_LABEL_HINTS_RAW = os.environ.get(
    "AIR_WEB_LABEL_HINTS",
    "air aumtiotion,air automation,air automition,airauto",
).strip()
REQUIRE_MEDIA_IN_SOURCE_CHATS = os.environ.get("AIR_WEB_REQUIRE_MEDIA_IN_SOURCE_CHATS", "1").strip() != "0"
POLL_TIMEOUT = 30
SLEEP_ON_ERROR = 5
MAX_PROCESSED_KEYS = 800
MAX_DOWNLOAD_ENTRIES = 1200


def load_client():
    spec = importlib.util.spec_from_file_location("ovoo_air128_client", CLIENT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


client = load_client()


def load_watchlink_client():
    if not WATCHLINK_CLIENT_PATH or not os.path.exists(WATCHLINK_CLIENT_PATH):
        return None
    spec = importlib.util.spec_from_file_location("air_watchlink_refresher", WATCHLINK_CLIENT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watchlink_client = load_watchlink_client()


def parse_chat_id_list(raw_value):
    chat_ids = set()
    for item in re.split(r"[,\s]+", raw_value or ""):
        item = item.strip()
        if not item:
            continue
        try:
            chat_ids.add(int(item))
        except ValueError:
            continue
    return chat_ids


def normalize_hint_text(text):
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


SOURCE_CHAT_IDS = parse_chat_id_list(DEFAULT_SOURCE_CHAT_IDS_RAW)
LABEL_HINTS = [normalize_hint_text(item) for item in re.split(r"[,\n]+", DEFAULT_LABEL_HINTS_RAW) if normalize_hint_text(item)]


def load_state():
    if not os.path.exists(STATE_PATH):
        return {"last_update_id": 0, "processed_keys": [], "downloads": {}, "bot_username": BOT_USERNAME}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("State file must be an object")
        data.setdefault("last_update_id", 0)
        data.setdefault("processed_keys", [])
        data.setdefault("downloads", {})
        data.setdefault("bot_username", BOT_USERNAME)
        if not isinstance(data["processed_keys"], list):
            data["processed_keys"] = []
        if not isinstance(data["downloads"], dict):
            data["downloads"] = {}
        return data
    except Exception:
        return {"last_update_id": 0, "processed_keys": [], "downloads": {}, "bot_username": BOT_USERNAME}


def save_state(state):
    if state.get("_persist", True) is False:
        return
    with open(STATE_PATH, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, ensure_ascii=False)


def telegram_api(method, params=None):
    if BOT_TOKEN == "":
        raise RuntimeError("AIR_WEB_BOT_TOKEN is not set")

    data = None
    headers = {"User-Agent": "air-channel-web-uploader/1.0"}

    if params:
        data = urllib.parse.urlencode(params).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    api_bases = [BOT_API_BASE]
    official_base = "https://api.telegram.org/bot"
    if BOT_API_BASE != official_base and BOT_API_BASE.startswith(("http://127.0.0.1", "http://localhost")):
        api_bases.append(official_base)

    last_error = None
    body = ""
    for api_base in api_bases:
        url = api_base + BOT_TOKEN + "/" + method
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read().decode("utf-8", errors="replace")
            break
        except urllib.error.URLError as error:
            last_error = error
            if api_base == api_bases[-1]:
                raise
            continue
    if body == "" and last_error is not None:
        raise last_error

    payload = json.loads(body)
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description") or "Telegram API error")
    return payload.get("result")


def send_message(chat_id, text, reply_to_message_id=None):
    params = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
    }
    if reply_to_message_id:
        params["reply_to_message_id"] = reply_to_message_id
    return telegram_api("sendMessage", params)


def send_video(chat_id, file_id, caption=""):
    params = {
        "chat_id": chat_id,
        "video": file_id,
    }
    if caption:
        params["caption"] = caption
    return telegram_api("sendVideo", params)


def send_document(chat_id, file_id, caption=""):
    params = {
        "chat_id": chat_id,
        "document": file_id,
    }
    if caption:
        params["caption"] = caption
    return telegram_api("sendDocument", params)


def get_text_from_update_payload(payload):
    return str(payload.get("caption") or payload.get("text") or "").strip()


def clean_text_line(line):
    return re.sub(r"\s+", " ", str(line)).strip()


def unique_urls(urls):
    seen = set()
    result = []
    for url in urls:
        normalized = url.strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def extract_urls(text):
    return unique_urls(re.findall(r"https?://[^\s<>\"]+", text or ""))


def strip_urls(text):
    return re.sub(r"https?://[^\s<>\"]+", "", text or "")


def extract_raw_label(text):
    cleaned = strip_urls(text)
    lines = [clean_text_line(line) for line in cleaned.splitlines()]
    for line in lines:
        if not line:
            continue
        if line.startswith("/"):
            continue
        if re.search(r"[A-Za-z]", line):
            return line
    return ""


def extract_quality(text):
    match = re.search(r"\b(2160p|1440p|1080p|720p|480p|360p)\b", text, re.IGNORECASE)
    return match.group(1) if match else DEFAULT_DOWNLOAD_RESOLUTION


def extract_file_size(text):
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(GB|MB)\b", text, re.IGNORECASE)
    if not match:
        return DEFAULT_FILE_SIZE
    return match.group(1) + " " + match.group(2).upper()


def get_media_info(payload):
    if isinstance(payload.get("video"), dict):
        item = payload["video"]
        return {
            "media_type": "video",
            "file_id": str(item.get("file_id") or "").strip(),
            "file_unique_id": str(item.get("file_unique_id") or "").strip(),
        }
    if isinstance(payload.get("document"), dict):
        item = payload["document"]
        return {
            "media_type": "document",
            "file_id": str(item.get("file_id") or "").strip(),
            "file_unique_id": str(item.get("file_unique_id") or "").strip(),
        }
    return None


def get_bot_username(state):
    cached = str(state.get("bot_username") or BOT_USERNAME).strip().lstrip("@")
    if cached:
        return cached

    me = telegram_api("getMe")
    username = str(me.get("username") or "").strip().lstrip("@")
    if username:
        state["bot_username"] = username
        save_state(state)
    return username


def make_download_key(payload, raw_label):
    media = get_media_info(payload) or {}
    base = "|".join([
        str((payload.get("chat") or {}).get("id", "")),
        str(payload.get("message_id", "")),
        media.get("file_unique_id", ""),
        clean_text_line(raw_label),
    ])
    return "dl_" + hashlib.sha1(base.encode("utf-8")).hexdigest()[:20]


def trim_download_store(downloads):
    items = list(downloads.items())
    if len(items) <= MAX_DOWNLOAD_ENTRIES:
        return downloads
    return dict(items[-MAX_DOWNLOAD_ENTRIES:])


def register_media_download(payload, raw_label, state):
    media = get_media_info(payload)
    if not media or not media.get("file_id"):
        return ""

    username = get_bot_username(state)
    if username == "":
        return ""

    key = make_download_key(payload, raw_label)
    downloads = state.setdefault("downloads", {})
    downloads[key] = {
        "media_type": media["media_type"],
        "file_id": media["file_id"],
        "caption": get_text_from_update_payload(payload),
        "raw_label": raw_label,
        "created_at": int(time.time()),
    }
    state["downloads"] = trim_download_store(downloads)
    save_state(state)
    return f"https://t.me/{username}?start={key}"


def build_website_start_link(payload):
    if WEBSITE_START_BOT_USERNAME == "":
        return ""
    message_id = payload.get("message_id")
    if message_id in (None, ""):
        return ""
    try:
        start_value = int(message_id)
    except (TypeError, ValueError):
        start_value = str(message_id).strip()
    if start_value in ("", None):
        return ""
    return f"https://t.me/{WEBSITE_START_BOT_USERNAME}?start={start_value}"


def looks_like_automation_label(text):
    normalized = normalize_hint_text(text)
    if normalized == "":
        return False
    if not LABEL_HINTS:
        return True
    return any(hint and hint in normalized for hint in LABEL_HINTS)


def should_auto_process_payload(payload):
    chat = payload.get("chat") or {}
    chat_type = str(chat.get("type") or "").strip().lower()
    chat_id = chat.get("id")
    text = get_text_from_update_payload(payload)
    media = get_media_info(payload)

    try:
        chat_id_int = int(chat_id)
    except (TypeError, ValueError):
        chat_id_int = None

    if SOURCE_CHAT_IDS and chat_id_int in SOURCE_CHAT_IDS:
        if REQUIRE_MEDIA_IN_SOURCE_CHATS and not media:
            return False, "Ignored source chat status text without media"
        if text and not looks_like_automation_label(text):
            return False, "Ignored source chat media without automation label"
        return True, ""

    if chat_type == "private":
        return True, ""

    if not SOURCE_CHAT_IDS:
        return True, ""

    return False, "Ignored chat outside source watcher list"


def build_movie_download_title(parsed_movie, resolution, index, total):
    if parsed_movie.get("part_text"):
        return parsed_movie["part_text"]
    if total > 1:
        return f"{resolution} Part {index}"
    return resolution


def build_episode_download_title(parsed_series, resolution, index, total):
    season = parsed_series.get("season")
    episode = parsed_series.get("episode")
    if season and episode:
        base = f"S{int(season)} EP{int(episode)}"
        if total > 1:
            return f"{base} Link {index}"
        return base
    if total > 1:
        return f"{resolution} Link {index}"
    return resolution


def summarize_content_result(content_result):
    result = content_result.get("result") or {}
    lines = [
        "Mode: " + str(content_result.get("mode", "unknown")),
        "Title: " + str((content_result.get("parsed") or {}).get("title", "")),
        "Status: " + str(result.get("message", "No message")),
    ]
    if "videos_id" in result:
        lines.append("videos_id: " + str(result["videos_id"]))
    if "season_id" in result:
        lines.append("season_id: " + str(result["season_id"]))
    if "episode_id" in result:
        lines.append("episode_id: " + str(result["episode_id"]))
    return "\n".join(lines)


def extract_result_error_text(payload):
    if not isinstance(payload, dict):
        return clean_text_line(payload)
    for key in ("message", "error", "description", "raw"):
        value = clean_text_line(payload.get(key, ""))
        if value:
            return value
    return ""


def describe_content_failure(content_result):
    result = content_result.get("result") or {}
    attempts = content_result.get("attempts") or []
    detail = extract_result_error_text(result)
    if not detail and attempts:
        detail = extract_result_error_text((attempts[-1] or {}).get("result") or {})

    candidate = clean_text_line(content_result.get("matched_candidate", ""))
    if not candidate and attempts:
        candidate = clean_text_line((attempts[-1] or {}).get("candidate", ""))

    if candidate and detail:
        return f"{detail} (candidate: {candidate})"
    return detail or candidate


def upload_to_website(raw_label, download_urls=None, embed_url="", source_type=""):
    raw_label = clean_text_line(raw_label)
    if raw_label == "":
        return {"ok": False, "message": "Could not find a raw title/caption line"}

    embed_url = clean_text_line(embed_url) or DEFAULT_EMBED_URL
    source_type = clean_text_line(source_type) or DEFAULT_SOURCE_TYPE
    download_urls = unique_urls(download_urls or [])

    content_result = client.save_auto_label(raw_label, embed_url, source_type)
    if not content_result.get("result", {}).get("ok"):
        failure_message = "Content upload/import failed"
        failure_detail = describe_content_failure(content_result)
        if failure_detail:
            failure_message += "\n" + failure_detail
        return {
            "ok": False,
            "raw_label": raw_label,
            "content": content_result,
            "downloads": [],
            "message": failure_message,
        }

    text_for_meta = raw_label + "\n" + "\n".join(download_urls)
    resolution = extract_quality(text_for_meta)
    file_size = extract_file_size(text_for_meta)
    parsed_series = client.parse_series_label(raw_label)
    parsed_movie = client.parse_movie_label(raw_label)
    matched_candidate = clean_text_line((content_result or {}).get("matched_candidate", ""))

    download_results = []
    if parsed_series.get("valid"):
        series_name = matched_candidate or parsed_series["title"]
        for index, download_url in enumerate(download_urls, 1):
            link_title = build_episode_download_title(parsed_series, resolution, index, len(download_urls))
            result = client.add_episode_download(
                name=series_name,
                season=parsed_series["season"],
                link_title=link_title,
                resolution=resolution,
                file_size=file_size,
                download_url=download_url,
                in_app_download="0",
            )
            download_results.append(result)
    else:
        movie_name = matched_candidate or (
            parsed_movie["candidates"][0] if parsed_movie.get("candidates") else parsed_movie.get("title", raw_label)
        )
        for index, download_url in enumerate(download_urls, 1):
            link_title = build_movie_download_title(parsed_movie, resolution, index, len(download_urls))
            result = client.add_movie_download(
                name=movie_name,
                link_title=link_title,
                resolution=resolution,
                file_size=file_size,
                download_url=download_url,
                in_app_download="0",
            )
            download_results.append(result)

    return {
        "ok": True,
        "raw_label": raw_label,
        "embed_url": embed_url,
        "content": content_result,
        "downloads": download_results,
        "message": "Website upload flow completed",
    }


def process_update_payload_with_state(payload, state):
    text = get_text_from_update_payload(payload)
    if text == "":
        return {"ok": False, "message": "No caption/text found in message"}

    raw_label = extract_raw_label(text)
    urls = extract_urls(text)
    media_deeplink = build_website_start_link(payload) or register_media_download(payload, raw_label, state)
    download_urls = [url for url in urls if url != DEFAULT_EMBED_URL]
    if media_deeplink:
        download_urls.insert(0, media_deeplink)
    download_urls = unique_urls(download_urls)
    return upload_to_website(raw_label=raw_label, download_urls=download_urls, embed_url=DEFAULT_EMBED_URL, source_type=DEFAULT_SOURCE_TYPE)


def format_result_message(result):
    if not result.get("ok"):
        return "Web upload failed\n" + str(result.get("message", "Unknown error"))

    lines = [
        "Web upload done",
        "Label: " + str(result.get("raw_label", "")),
        summarize_content_result(result.get("content", {})),
        "Download rows added: " + str(len(result.get("downloads") or [])),
        "Embed source: fixed Google Drive preview",
    ]
    return "\n".join(lines)


def print_result_log(result):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if not result.get("ok"):
        print(f"[{stamp}] FAILED")
        print("  Label:", result.get("raw_label", ""))
        print("  Message:", result.get("message", "Unknown error"))
        return

    content = result.get("content") or {}
    parsed = content.get("parsed") or {}
    content_result = content.get("result") or {}
    print(f"[{stamp}] DONE")
    print("  Label:", result.get("raw_label", ""))
    print("  Mode:", content.get("mode", "unknown"))
    print("  Title:", parsed.get("title", ""))
    print("  Status:", content_result.get("message", ""))
    if "videos_id" in content_result:
        print("  videos_id:", content_result.get("videos_id"))
    if "season_id" in content_result:
        print("  season_id:", content_result.get("season_id"))
    if "episode_id" in content_result:
        print("  episode_id:", content_result.get("episode_id"))
    print("  Download rows:", len(result.get("downloads") or []))
    print("  Watch URL:", content_result.get("watch_url", ""))
def handle_start_payload(chat_id, message_id, start_arg, state):
    entry = (state.get("downloads") or {}).get(start_arg)
    if not entry:
        send_message(chat_id, "Download item not found or expired.", reply_to_message_id=message_id)
        return True

    media_type = entry.get("media_type")
    file_id = str(entry.get("file_id") or "").strip()
    caption = str(entry.get("caption") or "").strip()
    if media_type == "video" and file_id:
        send_video(chat_id, file_id, caption=caption)
        return True
    if media_type == "document" and file_id:
        send_document(chat_id, file_id, caption=caption)
        return True

    send_message(chat_id, "Media is not available for this item.", reply_to_message_id=message_id)
    return True


def truncate_text(value, limit=3500):
    value = str(value or "")
    if len(value) <= limit:
        return value
    return value[: limit - 20] + "\n...truncated..."


def split_pipe_args(arg):
    return [clean_text_line(part) for part in str(arg or "").split("|")]


def parse_watchlink_days(value, default=7):
    try:
        days = int(str(value or "").strip())
    except ValueError:
        return default
    return days if days in {1, 7, 15, 30, 365} else default


def ensure_watchlink_available(chat_id, message_id):
    if watchlink_client is not None:
        return True
    send_message(chat_id, "Watchlink helper is not available on this PC.", reply_to_message_id=message_id)
    return False


def handle_watchlink_test(arg, chat_id, message_id):
    if not ensure_watchlink_available(chat_id, message_id):
        return True
    url = clean_text_line(arg)
    if not url:
        send_message(chat_id, "Use: /wltest SOURCE_URL", reply_to_message_id=message_id)
        return True

    try:
        episodes = watchlink_client.discover_episode_links(url)
        result = watchlink_client.extract_embed_url(url)
    except Exception as error:
        send_message(chat_id, "Watchlink test failed\n" + str(error), reply_to_message_id=message_id)
        return True

    lines = ["Watchlink test"]
    if episodes:
        lines.append("Episodes: " + ", ".join(str(item.get("episode")) for item in episodes))
    else:
        lines.append("Episodes: none")
    if result.get("ok"):
        lines.extend([
            "Extract: OK",
            "Method: " + str(result.get("method", "")),
            "Embed: " + str(result.get("embed_url", "")),
        ])
        player_source = clean_text_line(result.get("player_source_url", ""))
        if player_source:
            lines.append("Player source detected, not saved as embed.")
    else:
        lines.extend([
            "Extract: FAILED",
            "Error: " + str(result.get("message") or result.get("error") or "Unknown error"),
        ])
    send_message(chat_id, truncate_text("\n".join(lines)), reply_to_message_id=message_id)
    return True


def handle_watchlink_add(arg, chat_id, message_id):
    if not ensure_watchlink_available(chat_id, message_id):
        return True
    parts = split_pipe_args(arg)
    if len(parts) < 2 or not parts[0] or not parts[1]:
        send_message(
            chat_id,
            "Use:\n/wladd SOURCE_URL | Series Name | Season | Episodes | Days\n"
            "Example:\n/wladd https://site/series/abc | Bachelor Point | 5 | all | 7",
            reply_to_message_id=message_id,
        )
        return True

    url = parts[0]
    label = parts[1]
    try:
        season = int(parts[2]) if len(parts) >= 3 and parts[2] else 1
    except ValueError:
        season = 1
    episodes_arg = parts[3] if len(parts) >= 4 and parts[3] else "all"
    days = parse_watchlink_days(parts[4] if len(parts) >= 5 else "", default=7)

    try:
        discovered = watchlink_client.discover_episode_links(url)
        if not discovered:
            send_message(chat_id, "No episode links found on that page.", reply_to_message_id=message_id)
            return True
        available = [item["episode"] for item in discovered]
        picked = watchlink_client.parse_episode_selection(episodes_arg, available)
        selected = [item for item in discovered if item["episode"] in picked]
        if not selected:
            send_message(chat_id, "No selected episode matched. Available: " + ", ".join(str(item) for item in available), reply_to_message_id=message_id)
            return True

        wl_state = watchlink_client.load_state()
        ok_count = 0
        failed = []
        for item in selected:
            job = watchlink_client.add_job(
                state=wl_state,
                mode="episode",
                url=item["url"],
                label=label,
                days=days,
                season=season,
                episode=item["episode"],
                source_type="embed",
            )
            result = watchlink_client.refresh_job(job, force=True)
            if result.get("ok"):
                ok_count += 1
            else:
                failed.append(str(item["episode"]) + ": " + str(result.get("message") or result.get("error") or "failed"))
        watchlink_client.save_state(wl_state)
    except Exception as error:
        send_message(chat_id, "Watchlink add failed\n" + str(error), reply_to_message_id=message_id)
        return True

    lines = [
        "Watchlink add done",
        "Series: " + label,
        "Season: " + str(season),
        "Episodes OK: " + str(ok_count) + "/" + str(len(selected)),
        "Days: " + str(days),
    ]
    if failed:
        lines.append("Failed:\n" + "\n".join(failed[:10]))
    send_message(chat_id, truncate_text("\n".join(lines)), reply_to_message_id=message_id)
    return True


def handle_watchlink_movie(arg, chat_id, message_id):
    if not ensure_watchlink_available(chat_id, message_id):
        return True
    parts = split_pipe_args(arg)
    if len(parts) < 2 or not parts[0] or not parts[1]:
        send_message(chat_id, "Use: /wlmovie SOURCE_URL | Movie Name | Days", reply_to_message_id=message_id)
        return True

    url = parts[0]
    label = parts[1]
    days = parse_watchlink_days(parts[2] if len(parts) >= 3 else "", default=7)
    try:
        wl_state = watchlink_client.load_state()
        job = watchlink_client.add_job(wl_state, "movie", url, label, days, source_type="embed")
        result = watchlink_client.refresh_job(job, force=True)
        watchlink_client.save_state(wl_state)
    except Exception as error:
        send_message(chat_id, "Watchlink movie failed\n" + str(error), reply_to_message_id=message_id)
        return True

    if result.get("ok"):
        send_message(chat_id, "Movie embed updated\n" + label + "\n" + str(result.get("embed_url", "")), reply_to_message_id=message_id)
    else:
        send_message(chat_id, "Movie embed failed\n" + str(result.get("message") or result.get("error") or "Unknown error"), reply_to_message_id=message_id)
    return True


def handle_watchlink_refresh(arg, chat_id, message_id):
    if not ensure_watchlink_available(chat_id, message_id):
        return True
    force = clean_text_line(arg).lower() in {"force", "now", "1", "yes"}
    try:
        wl_state = watchlink_client.load_state()
        active_jobs = [job for job in wl_state.get("jobs", []) if watchlink_client.job_is_active(job)]
        refreshed = 0
        failed = 0
        for job in active_jobs:
            result = watchlink_client.refresh_job(job, force=force)
            if result.get("skipped"):
                continue
            refreshed += 1
            if not result.get("ok"):
                failed += 1
        watchlink_client.save_state(wl_state)
    except Exception as error:
        send_message(chat_id, "Watchlink refresh failed\n" + str(error), reply_to_message_id=message_id)
        return True

    send_message(chat_id, f"Watchlink refresh done\nChecked: {refreshed}\nFailed: {failed}", reply_to_message_id=message_id)
    return True


def handle_command(text, chat_id, message_id, state):
    cleaned = clean_text_line(text)
    command = cleaned.split(" ", 1)[0].lower()
    arg = cleaned.split(" ", 1)[1].strip() if " " in cleaned else ""

    if command == "/start" and arg.startswith("dl_"):
        return handle_start_payload(chat_id, message_id, arg, state)

    if command in {"/wltest", "/wl_test"}:
        return handle_watchlink_test(arg, chat_id, message_id)

    if command in {"/wladd", "/wl_add"}:
        return handle_watchlink_add(arg, chat_id, message_id)

    if command in {"/wlmovie", "/wl_movie"}:
        return handle_watchlink_movie(arg, chat_id, message_id)

    if command in {"/wlrefresh", "/wl_refresh"}:
        return handle_watchlink_refresh(arg, chat_id, message_id)

    if command in {"/start", "/help"}:
        send_message(
            chat_id,
            "Same-channel website watcher is ready.\n"
            "Source chat media posts with automation caption will be processed automatically.\n"
            "Private chat text/media can also be tested manually.\n\n"
            "Watchlink commands:\n"
            "/wltest SOURCE_URL\n"
            "/wladd SOURCE_URL | Series Name | Season | Episodes | Days\n"
            "/wlmovie SOURCE_URL | Movie Name | Days\n"
            "/wlrefresh force",
            reply_to_message_id=message_id,
        )
        return True

    if command == "/status":
        send_message(
            chat_id,
            "Air web channel watcher is ready.\n"
            "Source chats: " + (", ".join(str(item) for item in sorted(SOURCE_CHAT_IDS)) if SOURCE_CHAT_IDS else "all") + "\n"
            "Embed source: " + DEFAULT_EMBED_URL,
            reply_to_message_id=message_id,
        )
        return True

    return False


def process_update(update, state):
    update_id = int(update.get("update_id", 0))
    payload = update.get("message") or update.get("edited_message") or update.get("channel_post") or update.get("edited_channel_post")
    if not isinstance(payload, dict):
        state["last_update_id"] = max(state.get("last_update_id", 0), update_id)
        return

    chat = payload.get("chat") or {}
    chat_id = chat.get("id")
    message_id = payload.get("message_id")
    processed_key = f"{chat_id}:{message_id}"

    if processed_key in state.get("processed_keys", []):
        state["last_update_id"] = max(state.get("last_update_id", 0), update_id)
        return

    text = get_text_from_update_payload(payload)
    if text.startswith("/"):
        if chat_id is not None and message_id is not None:
            handle_command(text, chat_id, message_id, state)
        state.setdefault("processed_keys", []).append(processed_key)
        state["processed_keys"] = state["processed_keys"][-MAX_PROCESSED_KEYS:]
        state["last_update_id"] = max(state.get("last_update_id", 0), update_id)
        save_state(state)
        return

    should_process, ignore_reason = should_auto_process_payload(payload)
    if not should_process:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{stamp}] SKIP")
        print("  Chat:", chat_id)
        print("  Reason:", ignore_reason)
        state.setdefault("processed_keys", []).append(processed_key)
        state["processed_keys"] = state["processed_keys"][-MAX_PROCESSED_KEYS:]
        state["last_update_id"] = max(state.get("last_update_id", 0), update_id)
        save_state(state)
        return

    result = process_update_payload_with_state(payload, state)
    print_result_log(result)
    if chat_id is not None and message_id is not None:
        send_message(chat_id, format_result_message(result), reply_to_message_id=message_id)

    state.setdefault("processed_keys", []).append(processed_key)
    state["processed_keys"] = state["processed_keys"][-MAX_PROCESSED_KEYS:]
    state["last_update_id"] = max(state.get("last_update_id", 0), update_id)
    save_state(state)


def run_bot():
    state = load_state()
    username = get_bot_username(state)
    print("Air channel web uploader bot started.")
    print("Bot username:", username or "(unknown)")
    print("Bot API base:", BOT_API_BASE)
    print("Fixed embed source:", DEFAULT_EMBED_URL)
    print("Source chat watcher IDs:", sorted(SOURCE_CHAT_IDS) if SOURCE_CHAT_IDS else "(all chats)")
    print("Media required in source chats:", REQUIRE_MEDIA_IN_SOURCE_CHATS)
    print("Automation label hints:", LABEL_HINTS or "(any)")
    print("Waiting for new Telegram messages...")
    while True:
        try:
            updates = telegram_api(
                "getUpdates",
                {
                    "offset": state.get("last_update_id", 0) + 1,
                    "timeout": POLL_TIMEOUT,
                    "allowed_updates": json.dumps(["message", "edited_message", "channel_post", "edited_channel_post"]),
                },
            )
            for update in updates:
                process_update(update, state)
        except KeyboardInterrupt:
            print("Stopped.")
            return 0
        except urllib.error.HTTPError as error:
            print("Telegram HTTP error:", error)
            time.sleep(SLEEP_ON_ERROR)
        except Exception as error:
            print("Bot error:", error)
            time.sleep(SLEEP_ON_ERROR)


def main():
    return run_bot()


if __name__ == "__main__":
    sys.exit(main())
