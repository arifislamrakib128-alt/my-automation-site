import argparse
import base64
import concurrent.futures
import http.cookiejar
import html
import json
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


ANIMEDEKHO_BASE = "https://animedekho.app"
DEFAULT_API_BASE = "https://universalmoviezone.xyz/index.php/api128"
DEFAULT_API_KEY = "rkb128"
DEFAULT_SOURCE_TYPE = "embed"
DEFAULT_FETCH_TIMEOUT = 20
DEFAULT_FETCH_ATTEMPTS = 2
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
COOKIE_JAR = http.cookiejar.CookieJar()
URL_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(COOKIE_JAR))
THREAD_LOCAL = threading.local()
API_SEMAPHORES = {}
API_SEMAPHORES_LOCK = threading.Lock()


def get_url_opener():
    opener = getattr(THREAD_LOCAL, "url_opener", None)
    if opener is None:
        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
        THREAD_LOCAL.url_opener = opener
    return opener


def get_api_semaphore(limit):
    limit = int(limit or 0)
    if limit < 1:
        return None
    with API_SEMAPHORES_LOCK:
        semaphore = API_SEMAPHORES.get(limit)
        if semaphore is None:
            semaphore = threading.BoundedSemaphore(limit)
            API_SEMAPHORES[limit] = semaphore
        return semaphore


def normalize_url(value):
    value = html.unescape(str(value or "")).strip()
    if value.startswith("/"):
        value = ANIMEDEKHO_BASE + value
    value = value.split("#", 1)[0].split("?", 1)[0].rstrip("/") + "/"
    parts = urllib.parse.urlsplit(value)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/%")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def fetch_text(url, timeout=DEFAULT_FETCH_TIMEOUT, referer="", attempts=DEFAULT_FETCH_ATTEMPTS):
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    attempts = max(1, int(attempts or 1))
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            with get_url_opener().open(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                print(f"[FETCH RETRY {attempt + 1}/{attempts}] {url} error={exc}", flush=True)
                time.sleep(0.8 * attempt)
    raise last_error


def extract_verify_url(page_html):
    match = re.search(
        r"https://animedekho\.app/24hr/verify\.php\?[^\"'<> \t\r\n]+",
        page_html,
        re.IGNORECASE,
    )
    return html.unescape(match.group(0)).strip() if match else ""


def fetch_animedekho_episode_page(episode_url):
    text = fetch_text(episode_url)
    if "data-src=" in text and '<span class="num">' in text:
        return text
    verify_url = extract_verify_url(text)
    if verify_url:
        fetch_text(verify_url, referer=episode_url)
        text = fetch_text(episode_url)
    return text


def parse_tmdb_id(series_html):
    patterns = [
        r"/batch/get-links\.php\?id=(\d+)",
        r"themoviedb\.org/tv/(\d+)",
        r'"tmdb[_-]?id"\s*:\s*"?(\d+)"?',
    ]
    for pattern in patterns:
        match = re.search(pattern, series_html, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return 0


def strip_tags(value):
    value = re.sub(r"<[^>]+>", " ", str(value or ""))
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def title_from_slug(series_url):
    match = re.search(r"/serie/([^/]+)/?$", series_url, re.IGNORECASE)
    slug = match.group(1) if match else ""
    slug = re.sub(r"[-_]+", " ", slug)
    slug = re.sub(r"\s+", " ", slug).strip()
    return slug.title() if slug else ""


def ascii_title(value):
    value = str(value or "")
    replacements = {
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        "…": "...",
    }
    for old, new in replacements.items():
        value = value.replace(old, new)
    value = unicodedata.normalize("NFKD", value)
    value = value.encode("ascii", errors="ignore").decode("ascii")
    value = re.sub(r"\s+", " ", value).strip()
    return value


def clean_series_title(value, series_url):
    title = strip_tags(value)
    title = re.sub(r"\s*\|\s*AnimeDekho\s*$", "", title, flags=re.IGNORECASE)
    title = re.split(r"\s+[–-]\s+All Seasons", title, maxsplit=1, flags=re.IGNORECASE)[0]
    title = re.sub(r"\s*\([^)]*\b(Dub|Dubbed|Multi Audio)\b[^)]*\)\s*", " ", title, flags=re.IGNORECASE)
    title = re.sub(r"\s+", " ", title).strip(" -–|")
    if not re.search(r"[A-Za-z]", title):
        title = title_from_slug(series_url)
    title = ascii_title(title)
    return title or title_from_slug(series_url)


def parse_series_title(series_html, series_url):
    patterns = [
        r"<h1[^>]*>(.*?)</h1>",
        r"<meta[^>]+property=[\"']og:title[\"'][^>]+content=[\"']([^\"']+)",
        r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+property=[\"']og:title[\"']",
        r"<title[^>]*>(.*?)</title>",
    ]
    for pattern in patterns:
        match = re.search(pattern, series_html, re.IGNORECASE | re.DOTALL)
        if match:
            title = clean_series_title(match.group(1), series_url)
            if title:
                return title
    return title_from_slug(series_url)


def parse_episode_urls(series_html):
    urls = []
    patterns = [
        r"https?://animedekho\.app/epi/[^\"'<> \t\r\n]+",
        r"href=[\"']([^\"']*/epi/[^\"']+)[\"']",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, series_html, re.IGNORECASE):
            raw = match.group(1) if match.lastindex else match.group(0)
            url = normalize_url(raw)
            if url not in urls:
                urls.append(url)
    return urls


def parse_episode_from_url(url):
    match = re.search(r"/epi/[^/]*-(\d+)x(\d+)/?$", url, re.IGNORECASE)
    if not match:
        return None
    return {
        "season": int(match.group(1)),
        "episode": int(match.group(2)),
    }


def build_embed_url(tmdb_id, season, episode):
    return f"{ANIMEDEKHO_BASE}/embed/{tmdb_id}/{season}-{episode}"


def is_direct_animedekho_embed(url):
    parsed = urllib.parse.urlparse(str(url or ""))
    return parsed.netloc.lower().endswith("animedekho.app") and parsed.path.lower().startswith("/embed/")


def decode_base64_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    padded = value + ("=" * (-len(value) % 4))
    try:
        return base64.b64decode(padded).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def parse_episode_server_options(episode_url):
    text = fetch_animedekho_episode_page(episode_url)
    servers = []
    seen = set()
    pattern = re.compile(
        r"<a(?P<attrs>[^>]+data-src=\"(?P<src>[^\"]+)\"[^>]*)>\s*"
        r"<span class=\"num\">(?P<name>[^<]+)</span>",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        name = html.unescape(match.group("name")).strip()
        decoded = decode_base64_url(match.group("src"))
        if not name or not decoded:
            continue
        key = (name.lower(), decoded)
        if key in seen:
            continue
        seen.add(key)
        servers.append(
            {
                "order": len(servers) + 1,
                "name": name,
                "url": decoded,
                "provider_url": "",
            }
        )
    return servers


def extract_first_iframe_src(page_html):
    match = re.search(r"<iframe[^>]+src=[\"']([^\"']+)", page_html, re.IGNORECASE)
    if not match:
        return ""
    return html.unescape(match.group(1)).strip()


def resolve_provider_url(server_url, referer_url):
    request = urllib.request.Request(
        server_url,
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Referer": referer_url,
        },
    )
    try:
        with get_url_opener().open(request, timeout=DEFAULT_FETCH_TIMEOUT) as response:
            body = response.read().decode("utf-8", errors="replace")
    except Exception:
        return server_url
    iframe_src = extract_first_iframe_src(body)
    return iframe_src or server_url


def choose_preferred_server(servers, preferred_names):
    if not servers:
        return None
    normalized = [item.strip().lower() for item in preferred_names if item.strip()]
    for preferred in normalized:
        for server in servers:
            if server["name"].strip().lower() == preferred:
                return server
    return servers[0]


def preferred_server_rank(server, preferred_names):
    name = str(server.get("name") or "").lower()
    preferred = [str(item).lower() for item in (preferred_names or [])]
    for index, preferred_name in enumerate(preferred):
        if preferred_name and preferred_name in name:
            return index
    return len(preferred) + int(server.get("order", 9999))


def call_api(api_base, api_key, endpoint, params, timeout=60):
    payload = dict(params)
    payload["key"] = api_key
    query = urllib.parse.urlencode(payload)
    url = api_base.rstrip("/") + "/" + endpoint.lstrip("/") + "?" + query
    request = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    except Exception as exc:
        return {
            "ok": False,
            "message": f"{type(exc).__name__}: {exc}",
            "http_status": 0,
            "url": url,
        }
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        data = parse_noisy_json_response(body)
    data["http_status"] = status
    data["url"] = url
    return data


def parse_noisy_json_response(body):
    decoder = json.JSONDecoder()
    starts = []
    for marker in ('{"ok"', '{"status"', "{"):
        index = body.find(marker)
        if index >= 0:
            starts.append(index)
    last_brace = body.rfind("{")
    if last_brace >= 0:
        starts.append(last_brace)
    for start in sorted(set(starts)):
        candidate = body[start:].lstrip()
        try:
            data, _ = decoder.raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            if start > 0:
                data["warning_prefix"] = body[:start][:500]
            return data
    return {"ok": False, "raw": body[:1000]}


def call_api_limited(api_base, api_key, endpoint, params, timeout=60, concurrency_limit=0):
    semaphore = get_api_semaphore(concurrency_limit)
    if semaphore is None:
        return call_api(api_base, api_key, endpoint, params, timeout=timeout)
    with semaphore:
        return call_api(api_base, api_key, endpoint, params, timeout=timeout)


def call_api_with_retries(
    api_base,
    api_key,
    endpoint,
    params,
    attempts=3,
    sleep_seconds=1.0,
    timeout=60,
    concurrency_limit=0,
):
    attempts = max(1, int(attempts or 1))
    last_result = {}
    for attempt in range(1, attempts + 1):
        result = call_api_limited(
            api_base,
            api_key,
            endpoint,
            params,
            timeout=timeout,
            concurrency_limit=concurrency_limit,
        )
        last_result = result
        if result.get("ok"):
            if attempt > 1:
                result["retry_attempt"] = attempt
            return result
        message = str(result.get("message") or result.get("raw") or "")
        tmdb_missing = "TMDB details not found" in message or "TMDB result not found" in message
        if tmdb_missing and str(params.get("tmdb_id", "")).strip() and str(params.get("q", "")).strip():
            fallback_params = dict(params)
            fallback_tmdb_id = fallback_params.pop("tmdb_id", "")
            print(
                f"[TMDB FALLBACK] id={fallback_tmdb_id} q={fallback_params.get('q')}",
                flush=True,
            )
            fallback_result = call_api_limited(
                api_base,
                api_key,
                endpoint,
                fallback_params,
                timeout=timeout,
                concurrency_limit=concurrency_limit,
            )
            if fallback_result.get("ok"):
                fallback_result["tmdb_fallback_from"] = fallback_tmdb_id
                return fallback_result
            result = fallback_result
            last_result = result
            message = str(result.get("message") or result.get("raw") or "")
        if result.get("http_status") == 403 or "Invalid API key" in message:
            return result
        if result.get("http_status") == 404 and tmdb_missing:
            return result
        if attempt < attempts:
            delay = sleep_seconds * attempt
            if result.get("http_status") == 500 or "fputs()" in message or "must be of type resource" in message:
                delay = max(delay, min(30, 5 * attempt))
            print(
                f"[RETRY {attempt + 1}/{attempts}] api fail "
                f"http={result.get('http_status')} message={message[:120]}",
                flush=True,
            )
            time.sleep(delay)
    return last_result


def collect_episode_jobs(series_url, tmdb_id_override=0, include_zero=False):
    series_html = fetch_text(series_url)
    tmdb_id = tmdb_id_override or parse_tmdb_id(series_html)
    series_title = parse_series_title(series_html, series_url)
    if tmdb_id < 1:
        print(f"[TMDB MISSING] {series_url} title={series_title}; uploading by title only", flush=True)

    jobs = []
    skipped = []
    seen = set()
    for url in parse_episode_urls(series_html):
        parsed = parse_episode_from_url(url)
        if not parsed:
            skipped.append({"url": url, "reason": "season/episode parse failed"})
            continue
        season = parsed["season"]
        episode = parsed["episode"]
        if (season < 1 or episode < 1) and not include_zero:
            skipped.append({"url": url, "season": season, "episode": episode, "reason": "season/episode zero skipped"})
            continue
        key = (season, episode)
        if key in seen:
            continue
        seen.add(key)
        jobs.append(
            {
                "source_url": url,
                "tmdb_id": tmdb_id,
                "season": season,
                "episode": episode,
                "embed_url": build_embed_url(tmdb_id, season, episode),
                "servers": [],
            }
        )

    jobs.sort(key=lambda item: (item["season"], item["episode"]))
    return tmdb_id, series_title, jobs, skipped


def process_upload_target(args, series_title, job, label, index, total_jobs, server_index, target):
    upload_url = target["url"]
    if target.get("needs_resolve"):
        upload_url = resolve_provider_url(upload_url, target.get("referer", ""))
    provider_note = target["provider_note"]
    server_name = target["server_name"]

    if getattr(args, "no_fallback_embed", False) and (
        is_direct_animedekho_embed(upload_url) or str(server_name or "").strip().lower() == "animedekho"
    ):
        print(
            f"[SKIP {index}/{total_jobs}.{server_index}] {label} direct AnimeDekho embed blocked url={upload_url}",
            flush=True,
        )
        return {
            "ok": False,
            "skipped": True,
            "direct_animedekho_blocked": True,
            "job_index": index,
            "server_index": server_index,
            "server_name": server_name,
            "upload_url": upload_url,
            **job,
        }

    if args.dry_run:
        print(f"[DRY {index}/{total_jobs}.{server_index}] {label}{provider_note} -> {upload_url}", flush=True)
        return {
            "ok": True,
            "dry_run": True,
            "job_index": index,
            "server_index": server_index,
            "server_name": server_name,
            "upload_url": upload_url,
            **job,
        }

    if getattr(args, "legacy_api", False):
        params = {
            "q": series_title,
            "tmdb_id": job["tmdb_id"],
            "season": job["season"],
            "episode": job["episode"],
            "video_url": upload_url,
            "source_type": args.source_type,
        }
    else:
        params = {
            "q": series_title,
            "type": "anime",
            "season": job["season"],
            "episode": job["episode"],
            "video_url": upload_url,
            "source_type": args.source_type,
            "bulk": "1",
            "skip_thumbnail": "1",
            "skip_images": "1",
        }
        if int(job.get("tmdb_id") or 0) > 0:
            params["tmdb_id"] = job["tmdb_id"]
    if server_name:
        params["server_name"] = server_name
        params["server_label"] = server_name
        params["label"] = server_name
    if args.append_server:
        params["append_server"] = "1"
    if getattr(args, "replace_animedekho_embed", False):
        params["replace_animedekho_embed"] = "1"
    result = call_api_with_retries(
        args.api_base,
        args.api_key,
        "save_episode",
        params,
        attempts=getattr(args, "api_retries", 3),
        timeout=getattr(args, "api_timeout", 60),
        concurrency_limit=getattr(args, "api_concurrency", 0),
    )
    ok = bool(result.get("ok"))
    status = "OK" if ok else "FAIL"
    fail_note = "" if ok else f" message={result.get('message') or result.get('raw') or result.get('http_status')}"
    print(
        f"[{status} {index}/{total_jobs}.{server_index}] {label} "
        f"{provider_note} "
        f"episode_id={result.get('episode_id', '')} "
        f"watch={result.get('watch_url', '')}"
        f" url={upload_url}"
        f"{fail_note}",
        flush=True,
    )
    if args.sleep > 0:
        time.sleep(args.sleep)
    return {
        **job,
        "job_index": index,
        "server_index": server_index,
        "server_name": server_name,
        "upload_url": upload_url,
        "result": result,
    }


def process_episode_job(args, series_title, job, index, total_jobs):
    label = f"S{job['season']:02d}E{job['episode']:02d}"
    upload_targets = [
        {
            "url": job["embed_url"],
            "server_name": args.server_name,
            "provider_note": f" [{args.server_name}]" if args.server_name else "",
        }
    ]
    if args.provider_main:
        servers = parse_episode_server_options(job["source_url"])
        coverage_first = bool(getattr(args, "coverage_first", False))
        if args.resolve_all_servers and not coverage_first:
            for server in servers:
                server["provider_url"] = resolve_provider_url(server["url"], job["source_url"])
        elif not args.resolve_all_servers:
            chosen_for_resolve = choose_preferred_server(servers, args.preferred_server)
            if chosen_for_resolve:
                chosen_for_resolve["provider_url"] = resolve_provider_url(
                    chosen_for_resolve["url"],
                    job["source_url"],
                )
        chosen = choose_preferred_server(servers, args.preferred_server)
        if args.all_servers:
            upload_targets = []
            seen_urls = set()
            for server in sorted(servers, key=lambda item: preferred_server_rank(item, args.preferred_server)):
                upload_url = server.get("provider_url") or server["url"]
                if not upload_url or upload_url in seen_urls:
                    continue
                seen_urls.add(upload_url)
                server_name = args.server_name or server["name"]
                upload_targets.append(
                    {
                        "url": upload_url,
                        "needs_resolve": bool(coverage_first and args.resolve_all_servers and not server.get("provider_url")),
                        "referer": job["source_url"],
                        "server_name": server_name,
                        "provider_note": f" [{server_name}]",
                    }
                )
            if not upload_targets:
                if not getattr(args, "no_fallback_embed", False):
                    upload_targets = [
                        {
                            "url": job["embed_url"],
                            "server_name": args.server_name or "AnimeDekho",
                            "provider_note": f" [{args.server_name or 'AnimeDekho'}]",
                        }
                    ]
        elif chosen:
            server_name = args.server_name or chosen["name"]
            upload_targets = [
                {
                    "url": chosen.get("provider_url") or chosen["url"],
                    "server_name": server_name,
                    "provider_note": f" [{server_name}]",
                }
            ]
        job["servers"] = servers
        if upload_targets:
            job["embed_url"] = upload_targets[0]["url"]

    if not upload_targets:
        print(f"[SKIP {index}/{total_jobs}] {label} no servers found", flush=True)
        return [{"ok": False, "skipped": True, "job_index": index, **job}]

    indexed_targets = list(enumerate(upload_targets, start=1))
    if getattr(args, "coverage_first", False) and len(indexed_targets) > 1:
        results = []
        for server_index, target in indexed_targets:
            result = process_upload_target(args, series_title, job, label, index, total_jobs, server_index, target)
            results.append(result)
            if result.get("dry_run") or result.get("result", {}).get("ok"):
                break
        return results

    server_workers = max(1, int(getattr(args, "server_workers", 1) or 1))
    if server_workers > 1 and len(indexed_targets) > 1:
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(server_workers, len(indexed_targets))) as executor:
            futures = [
                executor.submit(
                    process_upload_target,
                    args,
                    series_title,
                    job,
                    label,
                    index,
                    total_jobs,
                    server_index,
                    target,
                )
                for server_index, target in indexed_targets
            ]
            for future in concurrent.futures.as_completed(futures):
                results.append(future.result())
        return sorted(results, key=lambda item: item.get("server_index", 0))

    return [
        process_upload_target(args, series_title, job, label, index, total_jobs, server_index, target)
        for server_index, target in indexed_targets
    ]


def run_upload(args):
    if args.all_servers:
        args.provider_main = True
        args.resolve_all_servers = True
        args.append_server = True

    tmdb_id, series_title, jobs, skipped = collect_episode_jobs(
        args.series_url,
        tmdb_id_override=args.tmdb_id,
        include_zero=args.include_zero,
    )
    if args.limit:
        jobs = jobs[: args.limit]

    print(f"Series URL : {args.series_url}")
    print(f"Title      : {series_title}")
    print(f"TMDB ID    : {tmdb_id}")
    print(f"Episodes   : {len(jobs)}")
    print(f"Skipped    : {len(skipped)}")

    results = []
    episode_workers = max(1, int(getattr(args, "episode_workers", 1) or 1))
    if episode_workers > 1 and len(jobs) > 1:
        print(f"Episode workers: {min(episode_workers, len(jobs))}", flush=True)
        server_workers = max(1, int(getattr(args, "server_workers", 1) or 1))
        if server_workers > 1:
            print(f"Server workers : {server_workers}", flush=True)
        api_concurrency = int(getattr(args, "api_concurrency", 0) or 0)
        if api_concurrency > 0:
            print(f"API concurrency: {api_concurrency}", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(episode_workers, len(jobs))) as executor:
            futures = [
                executor.submit(process_episode_job, args, series_title, job, index, len(jobs))
                for index, job in enumerate(jobs, start=1)
            ]
            for future in concurrent.futures.as_completed(futures):
                results.extend(future.result())
    else:
        for index, job in enumerate(jobs, start=1):
            results.extend(process_episode_job(args, series_title, job, index, len(jobs)))

    results.sort(key=lambda item: (item.get("job_index", 0), item.get("server_index", 0)))

    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "series_url": args.series_url,
        "series_title": series_title,
        "tmdb_id": tmdb_id,
        "dry_run": bool(args.dry_run),
        "source_type": args.source_type,
        "episode_count": len(jobs),
        "count": len(results),
        "ok_count": sum(1 for item in results if item.get("dry_run") or item.get("result", {}).get("ok")),
        "fail_count": sum(1 for item in results if not (item.get("dry_run") or item.get("result", {}).get("ok"))),
        "skipped": skipped,
        "results": results,
    }
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved      : {output_path}")
    return summary


def build_parser():
    parser = argparse.ArgumentParser(description="Upload AnimeDekho series episodes to OVOO Api128.")
    parser.add_argument("series_url", help="AnimeDekho series URL, for example https://animedekho.app/serie/dr-stone/")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--api-key", default=DEFAULT_API_KEY)
    parser.add_argument("--tmdb-id", type=int, default=0, help="Override numeric TMDB/AnimeDekho id.")
    parser.add_argument("--source-type", default=DEFAULT_SOURCE_TYPE)
    parser.add_argument("--provider-main", action="store_true", help="Use real provider iframe URL as main episode URL.")
    parser.add_argument("--all-servers", action="store_true", help="Upload every discovered provider server for each episode.")
    parser.add_argument("--coverage-first", action="store_true", help="In all-server mode, stop each episode after the first successful server upload.")
    parser.add_argument("--server-name", default="", help="Fixed server name label. By default provider names are used.")
    parser.add_argument("--append-server", action="store_true", help="Ask the API to add another same-name/same-order episode row instead of replacing the existing one.")
    parser.add_argument(
        "--preferred-server",
        action="append",
        default=["HydraX", "VidStream", "Vidmoly", "VidCloud"],
        help="Preferred server name order for --provider-main. Can be repeated.",
    )
    parser.add_argument("--resolve-all-servers", action="store_true", help="Resolve every server wrapper to provider iframe URL.")
    parser.add_argument("--include-zero", action="store_true", help="Try episode 0 too.")
    parser.add_argument("--legacy-api", action="store_true", help="Use the old save_episode request shape; no bulk/skip flags.")
    parser.add_argument("--no-fallback-embed", action="store_true", help="Skip episodes when provider server links are not found instead of using AnimeDekho embed.")
    parser.add_argument("--replace-animedekho-embed", action="store_true", help="Ask API to replace existing AnimeDekho direct embed rows with provider links.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--sleep", type=float, default=0.25)
    parser.add_argument("--api-retries", type=int, default=3)
    parser.add_argument("--api-timeout", type=int, default=60, help="Seconds before one API upload attempt is treated as failed.")
    parser.add_argument("--api-concurrency", type=int, default=0, help="Max API upload requests in flight in this process. 0 means unlimited.")
    parser.add_argument("--episode-workers", type=int, default=1, help="Upload multiple episodes from the same card at once.")
    parser.add_argument("--server-workers", type=int, default=1, help="Upload multiple servers from the same episode at once.")
    parser.add_argument("--output", default="")
    return parser


def main():
    args = build_parser().parse_args()
    run_upload(args)


if __name__ == "__main__":
    main()
