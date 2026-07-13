import argparse
import base64
import json
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


DEFAULT_PROFILE_HINT = "Arif Islam"
DEFAULT_OUTPUT_NAME = "animedekho_test_result.json"
DEFAULT_CDP_PORT = 9222

CHROME_PATH_CANDIDATES = [
    Path(r"C:\Users\User\AppData\Local\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]

USER_DATA_CANDIDATES = [
    Path(r"C:\Users\User\AppData\Local\Google\Chrome\User Data"),
]

PROVIDER_HINTS = [
    "hydrax",
    "vidmoly",
    "vidsrc",
    "vidcloud",
    "vidstream",
    "streamtape",
    "streamwish",
    "streamhub",
    "filemoon",
    "mixdrop",
    "dood",
    "upstream",
    "voe",
    "sibnet",
    "ok.ru",
    "mp4upload",
    "player",
    "embed",
]

NOISE_HINTS = [
    "google",
    "gstatic",
    "doubleclick",
    "googlesyndication",
    "googletagmanager",
    "google-analytics",
    "analytics",
    "facebook",
    "twitter",
    "recaptcha",
    "fontawesome",
    "bootstrap",
    "jquery",
    "cloudflare",
    "youtube",
    "youtu.be",
    "vimeo",
    "css",
    ".png",
    ".jpg",
    ".jpeg",
    ".svg",
    ".gif",
    ".webp",
    ".ico",
]

DIRECT_VIDEO_HINTS = [
    ".m3u8",
    ".mp4",
    ".mpd",
    ".m4s",
    ".ts",
    ".mkv",
    ".webm",
    "master.m3u8",
    "playlist.m3u8",
    "manifest",
    "video/",
    "source=",
    "file=",
    "url=",
]

SOFT_CANDIDATE_HINTS = [
    "manifest",
    "playlist",
    "segment",
    "chunk",
    "media",
    "video",
    "stream",
    "source",
    "file",
    "load",
    "play",
    "watch",
    "iframe",
    "player",
    "download",
    "token",
    "signature",
    "expires",
    "expiry",
    "key=",
    "v=",
    "id=",
    "ajax",
    "api",
]

INTERESTING_RESOURCE_TYPES = {
    "document",
    "fetch",
    "iframe",
    "media",
    "other",
    "xhr",
}

MEDIA_CONTENT_TYPE_HINTS = [
    "video/",
    "audio/",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "application/dash+xml",
    "application/octet-stream",
]

STATIC_ASSET_SUFFIXES = (
    ".css",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".map",
    ".png",
    ".svg",
    ".ttf",
    ".webp",
    ".woff",
    ".woff2",
)

DOM_ATTRS = [
    "src",
    "href",
    "data-src",
    "data-url",
    "data-href",
    "data-embed",
    "data-player",
]


def unique_keep_order(values):
    seen = set()
    ordered = []
    for value in values:
        if not value:
            continue
        cleaned = normalize_url(value)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        ordered.append(cleaned)
    return ordered


def normalize_url(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    return value


def is_http_url(value):
    value = normalize_url(value)
    return value.startswith("http://") or value.startswith("https://")


def has_noise(url):
    lower = url.lower()
    return any(hint in lower for hint in NOISE_HINTS)


def is_embed_candidate(url):
    url = normalize_url(url)
    if not is_http_url(url):
        return False

    lower = url.lower()
    if has_noise(lower):
        return False

    if any(hint in lower for hint in PROVIDER_HINTS):
        return True

    if any(hint in lower for hint in DIRECT_VIDEO_HINTS):
        return True

    parsed = urlparse(lower)
    path = parsed.path or ""
    return (
        "/embed" in path
        or "/e/" in path
        or "/player" in path
        or "/stream" in path
    )


def rank_url(url):
    lower = url.lower()
    score = 0
    if any(hint in lower for hint in PROVIDER_HINTS):
        score += 50
    if any(hint in lower for hint in DIRECT_VIDEO_HINTS):
        score += 30
    if "/embed" in lower or "/player" in lower:
        score += 20
    if has_noise(lower):
        score -= 100
    return score


def get_url_host(url):
    parsed = urlparse(normalize_url(url))
    return (parsed.netloc or "").lower()


def has_static_asset_suffix(url):
    path = (urlparse(normalize_url(url)).path or "").lower()
    return path.endswith(STATIC_ASSET_SUFFIXES)


def looks_like_media_content_type(content_type):
    lower = (content_type or "").lower()
    return any(hint in lower for hint in MEDIA_CONTENT_TYPE_HINTS)


def is_possible_candidate(
    url,
    page_host="",
    resource_type="",
    content_type="",
    source="",
):
    url = normalize_url(url)
    if not is_http_url(url):
        return False

    lower = url.lower()
    if has_noise(lower) or has_static_asset_suffix(url):
        return False

    if is_embed_candidate(url):
        return True

    if looks_like_media_content_type(content_type):
        return True

    if resource_type == "media":
        return True

    if any(hint in lower for hint in SOFT_CANDIDATE_HINTS):
        return True

    parsed = urlparse(lower)
    host = parsed.netloc or ""
    path = parsed.path or ""
    query = parsed.query or ""

    if (
        host
        and page_host
        and host != page_host
        and (
            resource_type in INTERESTING_RESOURCE_TYPES
            or source in {"dom", "frame", "runtime", "response"}
        )
        and (path.count("/") >= 1 or query)
    ):
        return True

    return False


def build_candidate_record(
    url,
    source,
    page_host="",
    resource_type="",
    content_type="",
):
    url = normalize_url(url)
    if not is_possible_candidate(
        url,
        page_host=page_host,
        resource_type=resource_type,
        content_type=content_type,
        source=source,
    ):
        return None

    lower = url.lower()
    parsed = urlparse(lower)
    host = parsed.netloc or ""
    reasons = []
    score = rank_url(url)

    if any(hint in lower for hint in SOFT_CANDIDATE_HINTS):
        score += 18
        reasons.append("soft-hint")

    if resource_type == "media":
        score += 25
        reasons.append("network-media")
    elif resource_type in {"xhr", "fetch"}:
        score += 12
        reasons.append(f"network-{resource_type}")
    elif resource_type in {"document", "iframe"}:
        score += 10
        reasons.append(f"network-{resource_type}")

    if looks_like_media_content_type(content_type):
        score += 35
        reasons.append("media-content-type")

    if page_host and host and host != page_host:
        score += 12
        reasons.append("cross-origin")

    if parsed.query:
        score += 4
        reasons.append("has-query")

    if source in {"runtime", "frame", "response"}:
        score += 6
        reasons.append(source)

    if any(hint in lower for hint in PROVIDER_HINTS):
        reasons.append("provider-hint")

    if any(hint in lower for hint in DIRECT_VIDEO_HINTS):
        reasons.append("direct-video-hint")

    return {
        "url": url,
        "score": score,
        "source": source,
        "resource_type": resource_type,
        "content_type": content_type,
        "reasons": unique_keep_order(reasons),
    }


def merge_candidate_records(records):
    merged = {}
    for record in records:
        if not record:
            continue

        existing = merged.get(record["url"])
        if not existing:
            merged[record["url"]] = {
                "url": record["url"],
                "score": record["score"],
                "sources": [record["source"]],
                "resource_types": [record["resource_type"]] if record["resource_type"] else [],
                "content_types": [record["content_type"]] if record["content_type"] else [],
                "reasons": list(record["reasons"]),
            }
            continue

        existing["score"] = max(existing["score"], record["score"])
        existing["sources"] = unique_keep_order(existing["sources"] + [record["source"]])
        if record["resource_type"]:
            existing["resource_types"] = unique_keep_order(
                existing["resource_types"] + [record["resource_type"]]
            )
        if record["content_type"]:
            existing["content_types"] = unique_keep_order(
                existing["content_types"] + [record["content_type"]]
            )
        existing["reasons"] = unique_keep_order(existing["reasons"] + record["reasons"])

    return sorted(
        merged.values(),
        key=lambda item: (item["score"], len(item["sources"]), item["url"]),
        reverse=True,
    )


def find_existing_path(candidates):
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def find_profile(user_data_dir, profile_hint):
    local_state_path = user_data_dir / "Local State"
    data = load_json(local_state_path)
    info_cache = data.get("profile", {}).get("info_cache", {})
    hint = (profile_hint or "").strip().lower()
    best = None

    for profile_dir, info in info_cache.items():
        searchable = [
            profile_dir,
            info.get("name", ""),
            info.get("shortcut_name", ""),
            info.get("gaia_name", ""),
            info.get("gaia_given_name", ""),
            info.get("user_name", ""),
        ]
        searchable_text = " | ".join(str(item) for item in searchable if item).lower()
        score = 0
        if hint and hint in searchable_text:
            score += 100
        if hint and searchable_text.startswith(hint):
            score += 30
        if profile_dir == data.get("profile", {}).get("last_used"):
            score += 10
        if profile_dir == "Default":
            score += 5
        if best is None or score > best["score"]:
            best = {
                "score": score,
                "profile_dir": profile_dir,
                "display_name": info.get("shortcut_name")
                or info.get("name")
                or profile_dir,
                "email": info.get("user_name", ""),
            }

    if best and best["score"] >= 100:
        return best

    if "Default" in info_cache:
        default_info = info_cache["Default"]
        return {
            "score": 0,
            "profile_dir": "Default",
            "display_name": default_info.get("shortcut_name")
            or default_info.get("name")
            or "Default",
            "email": default_info.get("user_name", ""),
        }

    if best:
        return best

    return {
        "score": 0,
        "profile_dir": "Default",
        "display_name": "Default",
        "email": "",
    }


def resolve_url(base_url, maybe_relative):
    maybe_relative = normalize_url(maybe_relative)
    if not maybe_relative:
        return ""
    if is_http_url(maybe_relative):
        return maybe_relative
    if maybe_relative.startswith(("javascript:", "mailto:", "#")):
        return ""
    return urljoin(base_url, maybe_relative)


def collect_dom_urls(page):
    script = f"""
    () => {{
        const attrs = {json.dumps(DOM_ATTRS)};
        const results = [];
        const seen = new Set();
        const nodes = document.querySelectorAll("iframe, video, source, a, [src], [href], [data-src], [data-url], [data-href], [data-embed], [data-player]");
        for (const node of nodes) {{
            const tag = (node.tagName || "").toLowerCase();
            for (const attr of attrs) {{
                const raw = node.getAttribute(attr);
                if (!raw) continue;
                const key = tag + "|" + attr + "|" + raw;
                if (seen.has(key)) continue;
                seen.add(key);
                results.push({{ tag, attr, value: raw }});
            }}
        }}
        return results;
    }}
    """
    try:
        return page.evaluate(script)
    except PlaywrightError:
        return []


def collect_runtime_urls(page):
    script = """
    () => {
        const results = [];
        const seen = new Set();
        const push = (kind, raw) => {
            if (!raw) return;
            const value = String(raw).trim();
            if (!value) return;
            const key = kind + "|" + value;
            if (seen.has(key)) return;
            seen.add(key);
            results.push({ kind, value });
        };

        for (const entry of performance.getEntriesByType("resource")) {
            push("performance", entry.name || "");
        }

        for (const node of document.querySelectorAll("video, audio")) {
            push("media-current-src", node.currentSrc || "");
            push("media-src", node.src || "");
        }

        for (const node of document.querySelectorAll("video source, audio source")) {
            push("media-source", node.src || node.getAttribute("src") || "");
        }

        for (const node of document.querySelectorAll("iframe")) {
            push("iframe-src", node.src || node.getAttribute("src") || "");
        }

        return results;
    }
    """
    try:
        return page.evaluate(script)
    except PlaywrightError:
        return []


def decode_base64_url(value):
    value = (value or "").strip()
    if not value:
        return ""
    padded = value + ("=" * (-len(value) % 4))
    try:
        decoded = base64.b64decode(padded).decode("utf-8", errors="replace")
    except Exception:
        return ""
    return normalize_url(decoded)


def extract_server_options(page):
    script = """
    () => Array.from(document.querySelectorAll(".bx-lst li a")).map((node, index) => {
        const nameNode = node.querySelector(".num");
        return {
            index: index + 1,
            name: (nameNode ? nameNode.textContent : node.textContent || `server-${index + 1}`).trim(),
            encoded: node.getAttribute("data-src") || "",
            href: node.getAttribute("href") || "",
        };
    })
    """
    try:
        raw_items = page.evaluate(script)
    except PlaywrightError:
        return []

    items = []
    for item in raw_items:
        encoded = item.get("encoded", "")
        decoded = decode_base64_url(encoded)
        items.append(
            {
                "index": item.get("index"),
                "name": item.get("name", "").strip(),
                "encoded": encoded,
                "decoded": decoded,
                "href": normalize_url(item.get("href", "")),
            }
        )
    return items


def collect_page_snapshot(page):
    snapshot = {
        "title": "",
        "url": page.url,
        "frames": [],
        "dom_urls": [],
        "performance_urls": [],
        "runtime_urls": [],
        "candidate_urls": [],
    }

    try:
        snapshot["title"] = page.title()
    except PlaywrightError:
        snapshot["title"] = ""

    frame_urls = []
    for frame in page.frames:
        frame_urls.append(frame.url)
    snapshot["frames"] = unique_keep_order(frame_urls)

    dom_urls = []
    dom_items = collect_dom_urls(page)
    for item in dom_items:
        resolved = resolve_url(page.url, item.get("value", ""))
        if resolved:
            dom_urls.append(resolved)
    snapshot["dom_urls"] = unique_keep_order(dom_urls)

    performance_urls = []
    runtime_urls = []
    runtime_items = collect_runtime_urls(page)
    for item in runtime_items:
        resolved = resolve_url(page.url, item.get("value", ""))
        if not resolved:
            continue
        if item.get("kind") == "performance":
            performance_urls.append(resolved)
        else:
            runtime_urls.append(resolved)
    snapshot["performance_urls"] = unique_keep_order(performance_urls)
    snapshot["runtime_urls"] = unique_keep_order(runtime_urls)

    combined = (
        snapshot["frames"]
        + snapshot["dom_urls"]
        + snapshot["performance_urls"]
        + snapshot["runtime_urls"]
    )
    page_host = get_url_host(page.url)
    snapshot["candidate_urls"] = [
        url
        for url in unique_keep_order(combined)
        if is_possible_candidate(url, page_host=page_host, source="snapshot")
    ]
    return snapshot


def port_is_open(port, host="127.0.0.1", timeout_seconds=0.5):
    try:
        with socket.create_connection((host, port), timeout=timeout_seconds):
            return True
    except OSError:
        return False


def wait_for_port(port, timeout_seconds=20):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if port_is_open(port):
            return True
        time.sleep(0.5)
    return False


def connect_cdp(playwright, cdp_port):
    browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
    deadline = time.time() + 10
    while time.time() < deadline:
        if browser.contexts:
            return browser, browser.contexts[0]
        time.sleep(0.5)
    raise RuntimeError("CDP attach holo, kintu browser context paoa gelo na.")


def launch_real_chrome_process(chrome_path, user_data_dir, profile_dir, target_url, cdp_port):
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    args = [
        str(chrome_path),
        f"--remote-debugging-port={cdp_port}",
        f"--user-data-dir={user_data_dir}",
        f"--profile-directory={profile_dir}",
        "--new-window",
        "--disable-blink-features=AutomationControlled",
        "about:blank",
    ]
    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def open_real_profile_context(
    playwright,
    chrome_path,
    user_data_dir,
    profile_dir,
    target_url,
    cdp_port,
):
    launch_meta = {
        "mode": "real-chrome-profile-cdp",
        "used_profile_dir": profile_dir,
        "cdp_port": cdp_port,
        "close_browser_when_done": False,
        "used_real_profile": True,
    }

    if port_is_open(cdp_port):
        browser, context = connect_cdp(playwright, cdp_port)
        launch_meta["mode"] = "attached-existing-cdp-chrome"
        return context, browser, None, launch_meta

    process = launch_real_chrome_process(
        chrome_path=chrome_path,
        user_data_dir=user_data_dir,
        profile_dir=profile_dir,
        target_url=target_url,
        cdp_port=cdp_port,
    )

    if not wait_for_port(cdp_port, timeout_seconds=25):
        if process.poll() is None:
            process.terminate()
        raise RuntimeError(
            "Real Arif Islam Chrome profile-e attach kora gelo na. "
            "Sob Chrome window bondho kore abar run korun. "
            "Normal Chrome khola thakle debug port active hoy na, tai adblock/extension-o dhora pore na."
        )

    browser, context = connect_cdp(playwright, cdp_port)
    return context, browser, process, launch_meta


def open_fallback_context(playwright):
    browser = playwright.chromium.launch(headless=True)
    context = browser.new_context()
    launch_meta = {
        "mode": "playwright-fallback-headless",
        "used_profile_dir": "",
        "cdp_port": None,
        "close_browser_when_done": True,
        "used_real_profile": False,
    }
    return context, browser, None, launch_meta


def unlock_animedekho_page(page, target_url):
    details = {
        "attempted_verify": False,
        "shortlink": "",
        "verification_value": "",
        "server_link_count": 0,
        "data_src_count": 0,
        "final_url": page.url,
    }

    try:
        details["data_src_count"] = page.locator("[data-src]").count()
    except PlaywrightError:
        details["data_src_count"] = 0

    try:
        if details["data_src_count"] > 0:
            details["server_link_count"] = page.locator(".bx-lst li a").count()
            details["final_url"] = page.url
            return details
    except PlaywrightError:
        pass

    shortlink = ""
    try:
        shortlink_locator = page.locator("input[name='shortlink']")
        if shortlink_locator.count() > 0:
            shortlink = normalize_url(shortlink_locator.first.input_value())
    except PlaywrightError:
        shortlink = ""

    details["shortlink"] = shortlink
    if not shortlink:
        details["final_url"] = page.url
        return details

    details["attempted_verify"] = True
    try:
        page.goto(shortlink, wait_until="domcontentloaded", timeout=60000)
    except PlaywrightTimeoutError:
        pass
    except PlaywrightError:
        pass

    try:
        page.wait_for_function(
            "() => !!localStorage.getItem('verification')",
            timeout=15000,
        )
    except PlaywrightTimeoutError:
        pass
    except PlaywrightError:
        pass

    try:
        page.wait_for_timeout(6000)
    except PlaywrightError:
        pass

    try:
        details["verification_value"] = page.evaluate(
            "() => localStorage.getItem('verification') || ''"
        )
    except PlaywrightError:
        details["verification_value"] = ""

    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    except PlaywrightTimeoutError:
        pass
    except PlaywrightError:
        pass

    try:
        page.wait_for_timeout(10000)
    except PlaywrightError:
        pass

    try:
        details["data_src_count"] = page.locator("[data-src]").count()
        details["server_link_count"] = page.locator(".bx-lst li a").count()
    except PlaywrightError:
        details["data_src_count"] = 0
        details["server_link_count"] = 0

    details["final_url"] = page.url
    return details


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Real Chrome profile embed extractor for AnimeDekho-style pages."
    )
    parser.add_argument("--url", help="Open this URL first.")
    parser.add_argument(
        "--profile-name",
        default=DEFAULT_PROFILE_HINT,
        help="Chrome profile name/email hint to search for.",
    )
    parser.add_argument(
        "--output",
        help="Optional JSON output path. Default is next to this script.",
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=DEFAULT_CDP_PORT,
        help="Chrome remote debugging port.",
    )
    return parser


def prompt_for_url(current_value):
    if current_value:
        return current_value.strip()
    print("URL den jetay jete chan.")
    entered = input(">>> URL: ").strip()
    return entered


def choose_working_page(context, target_url):
    pages = context.pages
    if pages:
        for page in reversed(pages):
            if normalize_url(page.url) == normalize_url(target_url):
                return page
        return pages[-1]
    return context.new_page()


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    target_url = prompt_for_url(args.url)
    if not target_url:
        print("Kon URL deya hoyni. Script bondho kora holo.")
        sys.exit(1)

    output_path = (
        Path(args.output).expanduser()
        if args.output
        else Path(__file__).with_name(DEFAULT_OUTPUT_NAME)
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    chrome_path = find_existing_path(CHROME_PATH_CANDIDATES)
    user_data_dir = find_existing_path(USER_DATA_CANDIDATES)

    if not chrome_path:
        print("Chrome path paoa gelo na.")
        sys.exit(1)

    if not user_data_dir:
        print("Chrome User Data path paoa gelo na.")
        sys.exit(1)

    profile = find_profile(user_data_dir, args.profile_name)
    if not profile:
        print("Kon Chrome profile paoa gelo na.")
        sys.exit(1)

    print("=" * 72)
    print("Real Chrome Profile Embed Extractor")
    print("=" * 72)
    print(f"Target URL          : {target_url}")
    print(f"Chrome Path         : {chrome_path}")
    print(f"Chrome User Data    : {user_data_dir}")
    print(
        f"Chosen Profile      : {profile['profile_dir']} "
        f"({profile['display_name']})"
    )
    print("Note                : Script nij theke adblock dey na.")
    print("                      Arif Islam profile-er nijer extension/cookie/session use korbe.")

    network_events = []
    network_event_seen = set()
    target_host = get_url_host(target_url)

    with sync_playwright() as p:
        launch_error = ""
        try:
            context, browser, process, launch_meta = open_real_profile_context(
                playwright=p,
                chrome_path=chrome_path,
                user_data_dir=user_data_dir,
                profile_dir=profile["profile_dir"],
                target_url=target_url,
                cdp_port=args.cdp_port,
            )
        except Exception as exc:
            launch_error = str(exc)
            print(f"\n[WARN] {launch_error}")
            print("Fallback mode-e fresh Playwright browser diye verify + extract try kora hocche.")
            context, browser, process, launch_meta = open_fallback_context(p)

        print(f"\nLaunch Mode         : {launch_meta['mode']}")
        print(f"CDP Port            : {launch_meta['cdp_port']}")

        def remember_network_event(
            url,
            source,
            resource_type="",
            content_type="",
            method="",
            status=None,
            frame_url="",
        ):
            url = normalize_url(url)
            if not is_http_url(url):
                return
            key = (
                source,
                resource_type,
                (content_type or "").lower(),
                method,
                status,
                url,
            )
            if key in network_event_seen:
                return
            network_event_seen.add(key)
            network_events.append(
                {
                    "url": url,
                    "source": source,
                    "resource_type": resource_type,
                    "content_type": content_type,
                    "method": method,
                    "status": status,
                    "frame_url": frame_url,
                }
            )

        def on_request(request):
            frame_url = ""
            try:
                frame_url = request.frame.url
            except PlaywrightError:
                frame_url = ""
            remember_network_event(
                url=request.url,
                source="request",
                resource_type=request.resource_type,
                method=request.method,
                frame_url=frame_url,
            )

        def on_response(response):
            frame_url = ""
            try:
                frame_url = response.request.frame.url
            except PlaywrightError:
                frame_url = ""
            remember_network_event(
                url=response.url,
                source="response",
                resource_type=response.request.resource_type,
                content_type=response.headers.get("content-type", ""),
                method=response.request.method,
                status=response.status,
                frame_url=frame_url,
            )

        context.on("request", on_request)
        context.on("response", on_response)

        page = choose_working_page(context, target_url)
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        except PlaywrightTimeoutError:
            print("Page load timeout hoise, but real Chrome open ache. Manual vabe continue korun.")
        except PlaywrightError as exc:
            print(f"Page open korte issue hoise: {exc}")

        unlock_details = unlock_animedekho_page(page, target_url)
        server_options = extract_server_options(page)

        if launch_meta["used_real_profile"] and not server_options:
            print("\nBrowser ekhon real Chrome profile diye open ache.")
            print("1. Jodi Arif Islam profile-e adblock/extension thake, ota ekhanei kaj korbe.")
            print("2. Episode/player page porjonto jan.")
            print("3. Player load hole ekhane fire asun.")
            input(">>> Shesh hole ENTER chapun: ")
            unlock_details["final_url"] = page.url
            server_options = extract_server_options(page)
        else:
            print("\nAuto Mode            : Verify + player detection nij theke cholse.")
            if unlock_details["shortlink"]:
                print(f"Verify Link          : {unlock_details['shortlink']}")
            print(f"Server Links Found   : {len(server_options)}")

        snapshots = []
        for open_page in context.pages:
            snapshots.append(collect_page_snapshot(open_page))

        network_candidate_records = []
        for event in network_events:
            record = build_candidate_record(
                event["url"],
                source=event["source"],
                page_host=target_host,
                resource_type=event["resource_type"],
                content_type=event["content_type"],
            )
            if record:
                network_candidate_records.append(record)

        page_candidate_records = []
        for snapshot in snapshots:
            page_host = get_url_host(snapshot["url"]) or target_host
            for url in snapshot["frames"]:
                page_candidate_records.append(
                    build_candidate_record(
                        url,
                        source="frame",
                        page_host=page_host,
                        resource_type="iframe",
                    )
                )
            for url in snapshot["dom_urls"]:
                page_candidate_records.append(
                    build_candidate_record(
                        url,
                        source="dom",
                        page_host=page_host,
                    )
                )
            for url in snapshot["runtime_urls"]:
                page_candidate_records.append(
                    build_candidate_record(
                        url,
                        source="runtime",
                        page_host=page_host,
                        resource_type="media",
                    )
                )
            for url in snapshot["performance_urls"]:
                page_candidate_records.append(
                    build_candidate_record(
                        url,
                        source="performance",
                        page_host=page_host,
                        resource_type="other",
                    )
                )
        for option in server_options:
            if option["decoded"]:
                page_candidate_records.append(
                    build_candidate_record(
                        option["decoded"],
                        source="server-option",
                        page_host=target_host,
                        resource_type="iframe",
                    )
                )

        candidate_details = merge_candidate_records(
            network_candidate_records + page_candidate_records
        )
        network_candidates = unique_keep_order(
            [record["url"] for record in network_candidate_records if record]
        )
        all_candidates = [item["url"] for item in candidate_details]

        result = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "requested_url": target_url,
            "launch": {
                "mode": launch_meta["mode"],
                "chrome_path": str(chrome_path),
                "user_data_dir": str(user_data_dir),
                "used_profile_dir": launch_meta["used_profile_dir"],
                "profile_search_hint": args.profile_name,
                "profile_display_name": profile["display_name"],
                "profile_email": profile["email"],
                "cdp_port": launch_meta["cdp_port"],
                "spawned_new_chrome_process": bool(process),
            },
            "launch_error": launch_error,
            "unlock": unlock_details,
            "server_options": server_options,
            "pages": snapshots,
            "network_events": network_events,
            "network_candidate_urls": network_candidates,
            "candidate_details": candidate_details,
            "candidate_embed_urls": all_candidates,
        }

        output_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        print("\n" + "=" * 72)
        print("RESULT")
        print("=" * 72)
        print(f"Open pages found     : {len(snapshots)}")
        print(f"Network events       : {len(network_events)}")
        print(f"Network candidates   : {len(network_candidates)}")
        print(f"Final embed matches  : {len(all_candidates)}")
        print(f"Server options       : {len(server_options)}")
        if server_options:
            print("\nDecoded server links:")
            for option in server_options[:20]:
                print(f"- {option['name']}: {option['decoded']}")
        if all_candidates:
            print("\nTop candidate embed links:")
            for index, item in enumerate(candidate_details[:20], start=1):
                source_text = ", ".join(item["sources"][:3])
                print(f"[{index}] ({item['score']}) {item['url']}")
                print(f"     source: {source_text}")
        else:
            print("\nKono clean embed link paoa jayni. JSON file e raw context save ache.")
        print(f"\nSaved JSON           : {output_path}")
        if launch_meta.get("close_browser_when_done"):
            browser.close()
            print("Browser              : Script shesh hole nij theke bondho hoye geche.")
        else:
            print("Chrome               : Open-i thakbe, jate session/extension noshto na hoy.")


if __name__ == "__main__":
    main()
