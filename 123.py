import argparse
import html
import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get(
    "AIR_WATCHLINK_STATE_PATH",
    os.path.join(BASE_DIR, "air_watchlink_refresher_state.json"),
).strip()
CLIENT_PATH = os.environ.get(
    "AIR_WEB_CLIENT_PATH",
    os.path.join(BASE_DIR, "ovoo_air128_client.py"),
).strip()

# Normal embed links expire ~23 hours → refresh every 23 hours
# Direct movie/anime/series links expire ~15 hours → refresh every 15 hours
REFRESH_NORMAL_SECONDS = int(os.environ.get("AIR_WATCHLINK_REFRESH_SECONDS", str(23 * 60 * 60)))
REFRESH_DIRECT_SECONDS = int(os.environ.get("AIR_WATCHLINK_REFRESH_DIRECT_SECONDS", str(15 * 60 * 60)))
REQUEST_TIMEOUT = int(os.environ.get("AIR_WATCHLINK_REQUEST_TIMEOUT", "45"))
USER_AGENT = os.environ.get(
    "AIR_WATCHLINK_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
)

DEFAULT_DURATION_DAYS = int(os.environ.get("AIR_WATCHLINK_DEFAULT_DAYS", "7"))
VALID_DURATION_DAYS = (1, 7, 15, 30)

# --- Telegram Bot Configuration ---
TELEGRAM_TOKEN = "8833885273:AAF9nXT6POstXxMod0-oc_YkiCnjOVYlBKE"
CURRENT_CHAT_ID = None

# --- TMDB Configuration ---
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")  # env var or directly set here

# Pending duration questions: chat_id -> {"url": ..., "asked_at": timestamp}
PENDING_DURATION = {}

DURATION_KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "1 দিন", "callback_data": "dur:1"},
            {"text": "7 দিন", "callback_data": "dur:7"},
            {"text": "15 দিন", "callback_data": "dur:15"},
            {"text": "30 দিন", "callback_data": "dur:30"},
        ]
    ]
}

def send_telegram_message(message, chat_id=None, reply_markup=None):
    target_chat = chat_id or CURRENT_CHAT_ID
    if not TELEGRAM_TOKEN or not target_chat:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": target_chat, "text": message}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    data = urllib.parse.urlencode(payload).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print(f"Telegram notification failed: {e}")


def answer_callback_query(callback_query_id):
    if not TELEGRAM_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/answerCallbackQuery"
    data = urllib.parse.urlencode({"callback_query_id": callback_query_id}).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass

def extract_page_title(html_text):
    match = re.search(r"<title>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL)
    if match:
        title = match.group(1).strip()
        title = re.split(r'[\u2014\u2013\u2022|:]|\s+-\s+', title)[0]
        title = re.sub(r"\[.*?\]", " ", title)
        title = re.sub(r"\(.*?\)", " ", title)
        title = re.sub(r"\bS\d{1,2}\b|\bSeason\s*\d{1,2}\b", " ", title, flags=re.IGNORECASE)
        bad_words = r"\b(MovieLinkBD\.com|MovieLinkBD|Watch Online|Download|Free|HD|1080p|720p|Mkv|Bluray|Dual Audio|Bengali Subbed|Bengali Dubbed|Bangla|Hindi|English|Tamil|Telugu|Malayalam|Kannada|Bhojpuri|Completed|ORG|Unrated|Web\-Rip|Webrip|WebDl|Web\-Dl|NF)\b"
        title = re.sub(bad_words, " ", title, flags=re.IGNORECASE)
        title = re.sub(r'\b(on|of|and|with|for)\b\s*$', '', title.strip(), flags=re.IGNORECASE)
        title = re.sub(r'[•\+\*~`^]+', " ", title)
        title = re.sub(r'\s{2,}', " ", title)
        return clean_text(title).strip(" -_•—–|:+*~")
    return "Auto Uploaded Media"

def clean_title_for_tmdb(title):
    noise = (
        r"\b(Dubbed|Subbed|Sub|Dub|Hindi|Tamil|Telugu|Kannada|Malayalam|Bengali|"
        r"Bangla|English|Dual Audio|Multi Audio|HD|4K|BluRay|"
        r"WEB-DL|WEBRip|HDCAM|CAM|480p|720p|1080p|x264|x265|HEVC|AAC)\b"
    )
    title = re.sub(noise, " ", title, flags=re.IGNORECASE)
    title = re.sub(r'[•\+\*~`^]+', " ", title)
    title = re.sub(r'\s{2,}', " ", title)
    return title.strip(" -_|:")

def tmdb_search_title(raw_title, is_series=False):
    if not TMDB_API_KEY or not raw_title:
        return raw_title
    search_title = clean_title_for_tmdb(raw_title)
    if not search_title:
        return raw_title
    try:
        endpoint = "tv" if is_series else "movie"
        query = urllib.parse.urlencode({"api_key": TMDB_API_KEY, "query": search_title, "language": "en-US", "page": 1})
        url = f"https://api.themoviedb.org/3/search/{endpoint}?{query}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("results", [])
        if results:
            title_key = "name" if is_series else "title"
            clean = results[0].get(title_key, "").strip()
            if clean:
                print(f"TMDB: '{search_title}' -> '{clean}'")
                return clean
    except Exception as e:
        print(f"TMDB search error: {e}")
    return raw_title

# ----------------------------------

WATCH_TEXT_PATTERNS = (
    "watch online", "watch now", "watchlink", "watch link",
    "stream", "server", "embed", "play",
)

EMBED_HOST_HINTS = (
    "embed", "player", "stream", "watch", "drive.google.com",
    "filemoon", "streamtape", "dood", "vidsrc", "superembed",
)

STATIC_ASSET_EXTENSIONS = (
    ".js", ".css", ".png", ".jpg", ".jpeg", ".webp",
    ".gif", ".svg", ".ico", ".woff", ".woff2", ".ttf",
)

def load_client():
    try:
        spec = importlib.util.spec_from_file_location("ovoo_air128_client", CLIENT_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception as e:
        print(f"Warning: Could not load client from {CLIENT_PATH}. Error: {e}")
        return None

client = load_client()

def clean_text(value):
    value = html.unescape(str(value or ""))
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()

def normalize_url(url, base_url):
    url = html.unescape(str(url or "")).strip().strip("\"' ")
    if not url or url.lower().startswith(("javascript:", "mailto:", "tel:")):
        return ""
    return urllib.parse.urljoin(base_url, url)

def clean_movielink_url(url):
    if not url:
        return ""
    # Extract only the play link structure up to the clean hash token
    match = re.search(r'(https?://play\.movielinkbd\.[a-zA-Z0-9.]+/watch/[A-Za-z0-9_.-]+)', url)
    if match:
        return match.group(1)
    return url

def fetch_url(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": urllib.parse.urljoin(url, "/"),
            "Upgrade-Insecure-Requests": "1",
        },
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "")
        charset_match = re.search(r"charset=([^;\s]+)", content_type, re.IGNORECASE)
        encoding = charset_match.group(1) if charset_match else "utf-8"
        return body.decode(encoding, errors="replace"), response.geturl()

def load_state():
    if not os.path.exists(STATE_PATH):
        return {"jobs": []}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return {"jobs": []}
        data.setdefault("jobs", [])
        if not isinstance(data["jobs"], list):
            data["jobs"] = []
        return data
    except Exception:
        return {"jobs": []}

def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, ensure_ascii=False)

def make_job_id(url, label, season="", episode=""):
    seed = "|".join([url, label, str(season), str(episode)])
    import hashlib
    return "wl_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]

def get_attr(tag, attr_name):
    match = re.search(attr_name + r"\s*=\s*(['\"])(.*?)\1", tag, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(2)
    return ""

def find_iframe_sources(html_text, base_url):
    sources = []
    for tag in re.findall(r"<iframe\b[^>]*>", html_text, flags=re.IGNORECASE | re.DOTALL):
        src = normalize_url(get_attr(tag, "src"), base_url)
        if src:
            sources.append(src)
    return unique_list(sources)

def extract_links(html_text, base_url):
    links = []
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html_text, flags=re.IGNORECASE | re.DOTALL):
        tag_attrs = match.group(1)
        href = normalize_url(get_attr(tag_attrs, "href"), base_url)
        if not href:
            continue
        text = clean_text(match.group(2))
        title = clean_text(get_attr(tag_attrs, "title"))
        css_class = clean_text(get_attr(tag_attrs, "class"))
        links.append({
            "url": href,
            "text": text,
            "hint": " ".join(part for part in (text, title, css_class) if part),
        })
    return links

def unique_list(values):
    seen = set()
    result = []
    for value in values:
        value = str(value or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result

def looks_like_embed_url(url):
    lowered = url.lower()
    path = urllib.parse.urlparse(lowered).path
    if path.endswith(STATIC_ASSET_EXTENSIONS):
        return False
    return any(hint in lowered for hint in EMBED_HOST_HINTS)

def score_watch_link(link):
    hint = (link.get("hint") or "").lower()
    url = (link.get("url") or "").lower()
    score = 0
    if "/getwatch/" in url:
        score += 100
    if "/watch/" in url:
        score += 80
    if "livekhela." in url:
        score -= 80
    for pattern in WATCH_TEXT_PATTERNS:
        if pattern in hint:
            score += 20
        if pattern.replace(" ", "") in url.replace("-", "").replace("_", ""):
            score += 8
    if looks_like_embed_url(url):
        score += 12
    if re.search(r"\bwatch\b|\bplay\b|\bserver\b", hint):
        score += 8
    return score

def pick_first_watch_link(html_text, base_url):
    links = extract_links(html_text, base_url)
    ranked = sorted(
        (link for link in links if score_watch_link(link) > 0),
        key=lambda item: score_watch_link(item),
        reverse=True,
    )
    return ranked[0] if ranked else None

def find_raw_embed_urls(html_text, base_url):
    urls = []
    urls.extend(find_iframe_sources(html_text, base_url))
    for match in re.finditer(r"""(?:(?:file|src|url|link)\s*[:=]\s*)?(['"])(https?://[^'"]+)\1""", html_text, re.IGNORECASE):
        url = html.unescape(match.group(2)).strip()
        if looks_like_embed_url(url):
            urls.append(url)
    return unique_list(urls)

def decode_js_string(value):
    value = html.unescape(str(value or ""))
    value = value.replace("\\/", "/")
    value = value.replace("\\u0026", "&")
    return value.strip()

def find_player_sources(html_text, base_url):
    sources = []
    patterns = (
        r"\b(?:const|let|var)\s+SRC\s*=\s*(['\"])(.*?)\1",
        r"\bfile\s*:\s*(['\"])(https?://.*?)(?<!\\)\1",
        r"\bsrc\s*:\s*(['\"])(https?://.*?)(?<!\\)\1",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, html_text, re.IGNORECASE | re.DOTALL):
            raw = match.group(2)
            source = normalize_url(decode_js_string(raw), base_url)
            if source and not urllib.parse.urlparse(source.lower()).path.endswith(STATIC_ASSET_EXTENSIONS):
                sources.append(source)
    return unique_list(sources)

def find_redirect_targets(html_text, base_url):
    targets = []
    patterns = (
        r"\btarget\s*=\s*(['\"])(.*?)\1",
        r"window\.location\.href\s*=\s*(['\"])(.*?)\1",
        r"<a\b[^>]*href\s*=\s*(['\"])([^'\"]*/watch/[^'\"]*)\1",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, html_text, re.IGNORECASE | re.DOTALL):
            url = normalize_url(match.group(2), base_url)
            if url:
                targets.append(url)
    return unique_list(targets)

def extract_embed_url(page_url):
    first_html, final_url = fetch_url(page_url)
    
    # 1. Direct clean play URL detection inside the source page string
    movielink_match = re.search(r'(https?://play\.movielinkbd\.[a-zA-Z0-9.]+/watch/[A-Za-z0-9_.-]+)', first_html)
    if movielink_match:
        cleaned_url = movielink_match.group(1)
        return {
            "ok": True, "embed_url": cleaned_url, "source_url": final_url,
            "watch_url": cleaned_url, "method": "direct-movielink-pattern"
        }

    player_sources = find_player_sources(first_html, final_url)
    if player_sources:
        cleaned_url = clean_movielink_url(player_sources[0])
        return {
            "ok": True, "embed_url": cleaned_url, "player_source_url": cleaned_url,
            "source_url": final_url, "watch_url": final_url, "method": "player-page",
        }

    direct_embeds = find_raw_embed_urls(first_html, final_url)
    if direct_embeds:
        cleaned_url = clean_movielink_url(direct_embeds[0])
        return {
            "ok": True, "embed_url": cleaned_url, "source_url": final_url,
            "watch_url": final_url, "method": "iframe/direct",
        }

    watch_link = pick_first_watch_link(first_html, final_url)
    if not watch_link:
        return {"ok": False, "message": "Could not find Watch Online/watchlink/embed link on page", "source_url": final_url}

    watch_html, watch_final_url = fetch_url(watch_link["url"])
    
    # 2. Check for clean play URL inside watch page
    movielink_match = re.search(r'(https?://play\.movielinkbd\.[a-zA-Z0-9.]+/watch/[A-Za-z0-9_.-]+)', watch_html)
    if movielink_match:
        cleaned_url = movielink_match.group(1)
        return {
            "ok": True, "embed_url": cleaned_url, "source_url": final_url,
            "watch_url": cleaned_url, "method": "watch-movielink-pattern"
        }

    redirect_targets = find_redirect_targets(watch_html, watch_final_url)
    for target in redirect_targets[:3]:
        target_html, target_final_url = fetch_url(target)
        
        # 3. Check for clean play URL inside redirect target pages
        movielink_match = re.search(r'(https?://play\.movielinkbd\.[a-zA-Z0-9.]+/watch/[A-Za-z0-9_.-]+)', target_html)
        if movielink_match:
            cleaned_url = movielink_match.group(1)
            return {
                "ok": True, "embed_url": cleaned_url, "source_url": final_url,
                "watch_url": cleaned_url, "method": "target-movielink-pattern"
            }

        target_sources = find_player_sources(target_html, target_final_url)
        if target_sources:
            cleaned_url = clean_movielink_url(target_sources[0])
            return {
                "ok": True, "embed_url": cleaned_url, "player_source_url": cleaned_url,
                "source_url": final_url, "watch_url": target_final_url, "method": "redirect-player-page",
                "watch_text": watch_link.get("text", ""),
            }
        target_embeds = find_raw_embed_urls(target_html, target_final_url)
        if target_embeds:
            cleaned_url = clean_movielink_url(target_embeds[0])
            return {
                "ok": True, "embed_url": cleaned_url, "source_url": final_url,
                "watch_url": target_final_url, "method": "redirect-embed", "watch_text": watch_link.get("text", ""),
            }

    watch_sources = find_player_sources(watch_html, watch_final_url)
    if watch_sources:
        cleaned_url = clean_movielink_url(watch_sources[0])
        return {
            "ok": True, "embed_url": cleaned_url, "player_source_url": cleaned_url,
            "source_url": final_url, "watch_url": watch_final_url, "method": "watch-player-page",
            "watch_text": watch_link.get("text", ""),
        }

    watch_embeds = find_raw_embed_urls(watch_html, watch_final_url)
    if watch_embeds:
        cleaned_url = clean_movielink_url(watch_embeds[0])
        return {
            "ok": True, "embed_url": cleaned_url, "source_url": final_url,
            "watch_url": watch_final_url, "method": "watch-link", "watch_text": watch_link.get("text", ""),
        }

    if looks_like_embed_url(watch_final_url):
        cleaned_url = clean_movielink_url(watch_final_url)
        return {
            "ok": True, "embed_url": cleaned_url, "source_url": final_url,
            "watch_url": watch_final_url, "method": "watch-url", "watch_text": watch_link.get("text", ""),
        }

    return {"ok": False, "message": "Watch page opened, but no iframe/embed URL was found", "source_url": final_url, "watch_url": watch_final_url}

def parse_episode_number(text, url=""):
    haystack = clean_text(text) + " " + str(url)
    patterns = (
        r"\bS\d{1,2}\s*E0*(\d{1,3})\b", r"\bEpisode\s*0*(\d{1,3})\b",
        r"\bEP\s*0*(\d{1,3})\b", r"[-_/]e?0*(\d{1,3})(?:[-_/]|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, haystack, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None

def discover_episode_links(series_page_url):
    try:
        page_html, final_url = fetch_url(series_page_url)
    except Exception:
        return []
    card_matches = list(re.finditer(
        r"<div\b[^>]*\bep-card\b[^>]*\bdata-ep\s*=\s*(['\"])\s*episode\s+(\d{1,3})\s*\1[^>]*>",
        page_html, flags=re.IGNORECASE | re.DOTALL,
    ))
    card_episodes = []
    for index, match in enumerate(card_matches):
        start = match.end()
        end = card_matches[index + 1].start() if index + 1 < len(card_matches) else len(page_html)
        block = page_html[start:end]
        href_match = re.search(r"href\s*=\s*(['\"])([^'\"]*/getWatch/[^'\"]*)\1", block, re.IGNORECASE | re.DOTALL)
        if not href_match:
            continue
        episode = int(match.group(2))
        card_episodes.append({
            "episode": episode, "url": normalize_url(href_match.group(2), final_url), "text": f"Episode {episode}",
        })
    if card_episodes:
        return sorted(card_episodes, key=lambda item: item["episode"])

    links = extract_links(page_html, final_url)
    episodes = []
    for link in links:
        episode = parse_episode_number(link.get("hint", ""), link.get("url", ""))
        if episode is None:
            continue
        episodes.append({
            "episode": episode, "url": link["url"], "text": link.get("text", ""),
        })

    deduped = {}
    for item in episodes:
        deduped.setdefault(item["episode"], item)
    return [deduped[key] for key in sorted(deduped)]

def expiry_timestamp(days):
    return int(time.time()) + int(days) * 24 * 60 * 60

def job_is_active(job):
    return int(job.get("expires_at") or 0) > int(time.time())

def save_embed_to_website(job, embed_url):
    if not client:
        return {"ok": False, "message": "Client not loaded properly."}
    
    source_type = job.get("source_type") or "embed"
    mode = job.get("mode")
    if mode == "episode":
        return client.save_episode(
            season=int(job["season"]),
            episode=int(job["episode"]),
            video_url=embed_url,
            name=job["label"],
            source_type=source_type,
        )
    return client.save_movie(
        video_url=embed_url,
        name=job["label"],
        source_type=source_type,
    )

def refresh_job(job, force=False):
    now = int(time.time())
    if not force and int(job.get("next_refresh_at") or 0) > now:
        return {"ok": True, "skipped": True, "message": "Not due yet"}
    if not job_is_active(job):
        return {"ok": False, "expired": True, "message": "Job expired"}

    extracted = extract_embed_url(job["url"])
    job["last_checked_at"] = now
    if not extracted.get("ok"):
        job["last_error"] = extracted.get("message", "Embed extraction failed")
        refresh_interval = REFRESH_DIRECT_SECONDS if job.get("link_type") == "direct" else REFRESH_NORMAL_SECONDS
        job["next_refresh_at"] = now + min(30 * 60, refresh_interval)
        return extracted

    embed_url = extracted["embed_url"]
    api_result = save_embed_to_website(job, embed_url)
    job["last_embed_url"] = embed_url
    job["last_watch_url"] = extracted.get("watch_url", "")
    job["last_method"] = extracted.get("method", "")
    job["last_api_result"] = api_result
    job["last_error"] = "" if api_result.get("ok") else str(api_result.get("message") or api_result.get("error") or "")
    refresh_interval = REFRESH_DIRECT_SECONDS if job.get("link_type") == "direct" else REFRESH_NORMAL_SECONDS
    job["next_refresh_at"] = now + refresh_interval
    return {
        "ok": bool(api_result.get("ok")),
        "embed_url": embed_url,
        "extract": extracted,
        "api": api_result,
    }

def add_job(state, mode, url, label, days, season="", episode="", source_type="embed", link_type="normal"):
    job = {
        "id": make_job_id(url, label, season, episode),
        "mode": mode,
        "url": url.strip(),
        "label": clean_text(label),
        "season": season,
        "episode": episode,
        "source_type": source_type or "embed",
        "link_type": link_type,  # "normal" = 23hr refresh, "direct" = 15hr refresh
        "created_at": int(time.time()),
        "expires_at": expiry_timestamp(days),
        "next_refresh_at": 0,
        "last_embed_url": "",
        "last_error": "",
    }
    state.setdefault("jobs", [])
    state["jobs"] = [item for item in state["jobs"] if item.get("id") != job["id"]]
    state["jobs"].append(job)
    return job

def print_result(job, result):
    prefix = f"[{job.get('id')}] {job.get('mode')} {job.get('label')}"
    if job.get("mode") == "episode":
        prefix += f" S{job.get('season')}E{job.get('episode')}"
        
    if result.get("ok"):
        print(prefix + " -> OK")
        if job.get("mode") == "episode":
            msg = f"✅ {job.get('label')} — Season {job.get('season')}, Episode {job.get('episode')} আপলোড হয়েছে।"
        else:
            msg = f"✅ Movie '{job.get('label')}' আপলোড হয়েছে।"
        send_telegram_message(msg)
        return

    error_msg = result.get("message") or result.get("error") or job.get("last_error", "Unknown error")
    print(prefix + " -> FAILED")
    send_telegram_message(f"❌ FAILED: {job.get('label')}\nError: {error_msg}")

def detect_link_type(url):
    """Detect if URL is a direct content link (anime/movie/series page) or a normal embed page."""
    lower = url.lower()
    if "/anime/" in lower or "/movie/" in lower or "/series/" in lower:
        return "direct"
    return "normal"


def process_automated_link(target_url, days=None):
    """Process a content link with a specific duration (days)."""
    global CURRENT_CHAT_ID
    if days is None:
        days = DEFAULT_DURATION_DAYS
    link_type = detect_link_type(target_url)
    refresh_label = "15 ঘণ্টা" if link_type == "direct" else "23 ঘণ্টা"
    try:
        html_text, final_url = fetch_url(target_url)
        page_title = extract_page_title(html_text)

        orig_match = re.search(r"<title>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL)
        orig_title = orig_match.group(1) if orig_match else page_title
        season_match = re.search(r"\bS(?:eason)?\s*0*(\d{1,2})\b", orig_title, re.IGNORECASE)
        season = int(season_match.group(1)) if season_match else 1

        url_lower = target_url.lower()
        is_movie_url = "/movie/" in url_lower
        is_series_url = "/series/" in url_lower or "/anime/" in url_lower

        # /movie/ URL hole episode discover korbo na
        discovered = discover_episode_links(target_url) if not is_movie_url else []

        # TMDB diye exact title nao
        is_series = is_series_url or bool(discovered)
        tmdb_title = tmdb_search_title(page_title, is_series=is_series)
        if tmdb_title and tmdb_title != page_title:
            send_telegram_message(f"🎬 TMDB title: {tmdb_title}")
            page_title = tmdb_title

        state = load_state()

        if is_series_url or discovered:
            if not discovered:
                send_telegram_message(
                    f"✅ Series/Anime হিসেবে ধরা হয়েছে, কিন্তু পেজে কোনো episode পাওয়া যায়নি।\n"
                    f"Title: {page_title}"
                )
                return

            send_telegram_message(
                f"⏳ Processing: \'{page_title}\'\n"
                f"📺 {len(discovered)}টি episode পাওয়া গেছে।\n"
                f"⏱ প্রতি {refresh_label} পর auto-refresh হবে।\n"
                f"📅 মেয়াদ: {days} দিন। অপেক্ষা করুন..."
            )
            for item in discovered:
                job = add_job(
                    state=state, mode="episode", url=item["url"], label=page_title,
                    days=days, season=season, episode=item["episode"],
                    source_type="embed", link_type=link_type,
                )
                result = refresh_job(job, force=True)
                print_result(job, result)
            save_state(state)
        else:
            send_telegram_message(
                f"⏳ Processing Movie: \'{page_title}\'\n"
                f"⏱ প্রতি {refresh_label} পর auto-refresh হবে।\n"
                f"📅 মেয়াদ: {days} দিন। অপেক্ষা করুন..."
            )
            job = add_job(
                state, "movie", target_url, page_title,
                days=days, source_type="embed", link_type=link_type,
            )
            result = refresh_job(job, force=True)
            save_state(state)
            print_result(job, result)

    except Exception as e:
        send_telegram_message(f"❌ Error handling link: {str(e)}")


def telegram_bot_poll_loop():
    global CURRENT_CHAT_ID, PENDING_DURATION
    print("Telegram Bot Automatic Refresher Running...")
    print("Waiting for links from Telegram...")
    offset = 0
    last_refresh_check = 0

    while True:
        now = int(time.time())

        # Background refresh — checks every 5 minutes
        if now - last_refresh_check > 300:
            last_refresh_check = now
            try:
                state = load_state()
                updated = False
                for job in state.get("jobs", []):
                    if job_is_active(job) and now >= int(job.get("next_refresh_at") or 0):
                        print(f"Background auto-refreshing: {job.get('label')} (ID: {job.get('id')})")
                        result = refresh_job(job, force=True)
                        print_result(job, result)
                        updated = True
                if updated:
                    save_state(state)
            except Exception as e:
                print(f"Background scheduler error: {e}")

        # Expire old pending questions after 5 minutes of no answer
        expired_pending = [cid for cid, p in PENDING_DURATION.items() if now - p.get("asked_at", 0) > 300]
        for cid in expired_pending:
            del PENDING_DURATION[cid]

        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates?offset={offset}&timeout=30"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=35) as response:
                data = json.loads(response.read().decode("utf-8"))
                if data.get("ok") and data.get("result"):
                    for update in data["result"]:
                        offset = update["update_id"] + 1

                        # Handle inline keyboard callback (duration button press)
                        callback = update.get("callback_query", {})
                        if callback:
                            cb_data = callback.get("data", "")
                            cb_chat_id = callback.get("message", {}).get("chat", {}).get("id")
                            cb_id = callback.get("id")
                            answer_callback_query(cb_id)
                            if cb_data.startswith("dur:") and cb_chat_id and cb_chat_id in PENDING_DURATION:
                                try:
                                    days = int(cb_data.split(":")[1])
                                except ValueError:
                                    days = DEFAULT_DURATION_DAYS
                                pending_url = PENDING_DURATION.pop(cb_chat_id)["url"]
                                CURRENT_CHAT_ID = cb_chat_id
                                send_telegram_message(f"✅ {days} দিনের জন্য সেট করা হয়েছে। শুরু হচ্ছে...", chat_id=cb_chat_id)
                                process_automated_link(pending_url, days=days)
                            continue

                        # Handle regular messages
                        message = update.get("message", {})
                        text = message.get("text", "").strip()
                        chat_id = message.get("chat", {}).get("id")

                        if chat_id and text.startswith(("http://", "https://")):
                            CURRENT_CHAT_ID = chat_id
                            # Ask user how many days before processing
                            PENDING_DURATION[chat_id] = {"url": text, "asked_at": int(time.time())}
                            link_type = detect_link_type(text)
                            refresh_note = "15 ঘণ্টা পর পর" if link_type == "direct" else "23 ঘণ্টা পর পর"
                            send_telegram_message(
                                f"🔗 লিংক পাওয়া গেছে!\n"
                                f"⏱ Auto-refresh: {refresh_note}\n\n"
                                f"📅 কতদিনের জন্য রাখতে চাও?",
                                chat_id=chat_id,
                                reply_markup=DURATION_KEYBOARD,
                            )
        except Exception as e:
            print(f"Polling error: {e}")
        time.sleep(1)

def main():
    telegram_bot_poll_loop()

if __name__ == "__main__":
    raise SystemExit(main())