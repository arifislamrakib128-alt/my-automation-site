import argparse
import concurrent.futures
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from animedekho_series_uploader import (
    ANIMEDEKHO_BASE,
    DEFAULT_API_KEY,
    DEFAULT_SOURCE_TYPE,
    call_api,
    fetch_text,
    normalize_url,
    run_upload,
)


DEFAULT_TEST_API_BASE = "https://test.universalmoviezone.xyz/index.php/api128"
SUMMARY_LOCK = threading.Lock()


def normalize_series_url(value):
    url = normalize_url(value)
    if not url.startswith(ANIMEDEKHO_BASE + "/serie/"):
        return ""
    if re.match(r"https://animedekho\.app/serie/(page/\d+/)?$", url, re.IGNORECASE):
        return ""
    return url


def parse_series_urls(page_html):
    urls = []
    seen = set()
    patterns = [
        r"https?://animedekho\.app/serie/[^\"'<> \t\r\n]+",
        r"href=[\"']([^\"']*/serie/[^\"']+)[\"']",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, page_html, re.IGNORECASE):
            raw = match.group(1) if match.lastindex else match.group(0)
            url = normalize_series_url(raw)
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def parse_next_page_url(page_html):
    patterns = [
        r"<link[^>]+rel=[\"']next[\"'][^>]+href=[\"']([^\"']+)",
        r"<a[^>]+class=[\"'][^\"']*next[^\"']*[\"'][^>]+href=[\"']([^\"']+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, page_html, re.IGNORECASE)
        if match:
            return normalize_url(match.group(1))
    return ""


def discover_series_urls(start_url, max_pages):
    urls = []
    seen = set()
    page_url = normalize_url(start_url)
    for page_index in range(1, max_pages + 1):
        print(f"[DISCOVER {page_index}/{max_pages}] {page_url}", flush=True)
        page_html = fetch_text(page_url)
        for url in parse_series_urls(page_html):
            if url not in seen:
                seen.add(url)
                urls.append(url)
        next_url = parse_next_page_url(page_html)
        if not next_url or next_url == page_url:
            break
        page_url = next_url
        time.sleep(0.2)
    return urls


def discover_series_urls_from_sitemap(sitemap_url):
    print(f"[SITEMAP] {sitemap_url}", flush=True)
    page_html = fetch_text(sitemap_url)
    return parse_series_urls(page_html)


def read_urls_from_file(path):
    urls = []
    seen = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        url = normalize_series_url(clean)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def safe_slug(series_url):
    match = re.search(r"/serie/([^/]+)/?$", series_url, re.IGNORECASE)
    slug = match.group(1) if match else "series"
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).strip("-") or "series"


def chunked(items, size):
    for index in range(0, len(items), size):
        yield index // size + 1, items[index:index + size]


def build_series_args(args, series_url, output_path):
    return SimpleNamespace(
        series_url=series_url,
        api_base=args.api_base,
        api_key=args.api_key,
        tmdb_id=0,
        source_type=args.source_type,
        provider_main=not args.all_servers,
        all_servers=args.all_servers,
        coverage_first=args.coverage_first,
        server_name="",
        append_server=args.all_servers and not args.coverage_first,
        preferred_server=["HydraX", "VidStream", "Vidmoly", "VidCloud"],
        resolve_all_servers=args.all_servers,
        include_zero=args.include_zero,
        dry_run=args.dry_run,
        limit=0,
        sleep=args.sleep,
        api_retries=args.api_retries,
        api_timeout=args.api_timeout,
        api_concurrency=args.api_concurrency,
        episode_workers=args.episode_workers,
        server_workers=args.server_workers,
        legacy_api=args.legacy_api,
        no_fallback_embed=args.no_fallback_embed,
        replace_animedekho_embed=args.replace_animedekho_embed,
        output=str(output_path),
    )


def has_episode_coverage(series_summary):
    results = series_summary.get("results") or []
    expected = {
        (item.get("season"), item.get("episode"))
        for item in results
        if item.get("season") is not None and item.get("episode") is not None
    }
    ok_episodes = {
        (item.get("season"), item.get("episode"))
        for item in results
        if item.get("dry_run") or item.get("result", {}).get("ok")
    }
    episode_count = int(series_summary.get("episode_count") or len(expected))
    if episode_count < 1:
        return False, 0, episode_count
    return len(ok_episodes) >= episode_count, len(ok_episodes), episode_count


def upload_one_card(args, series_url, absolute_index, total_cards, batch_number, card_index, output_dir):
    slug = safe_slug(series_url)
    series_output = output_dir / f"{absolute_index:04d}_{slug}.json"
    print(f"\n[CARD {absolute_index}/{total_cards} batch={batch_number}.{card_index}] {series_url}", flush=True)
    item = None
    card_retries = max(1, int(getattr(args, "card_retries", 1) or 1))
    for attempt in range(1, card_retries + 1):
        try:
            series_summary = run_upload(build_series_args(args, series_url, series_output))
            ok, episode_ok_count, episode_expected_count = has_episode_coverage(series_summary)
            item = {
                "ok": ok,
                "full_server_ok": series_summary.get("fail_count", 0) == 0 and series_summary.get("count", 0) > 0,
                "series_url": series_url,
                "series_title": series_summary.get("series_title", ""),
                "output": str(series_output),
                "episode_count": series_summary.get("episode_count", 0),
                "episode_ok_count": episode_ok_count,
                "episode_expected_count": episode_expected_count,
                "upload_count": series_summary.get("count", 0),
                "ok_count": series_summary.get("ok_count", 0),
                "fail_count": series_summary.get("fail_count", 0),
            }
            break
        except Exception as exc:
            if attempt < card_retries:
                print(f"[CARD RETRY {attempt + 1}/{card_retries}] {series_url} error={exc}", flush=True)
                time.sleep(min(5, attempt))
                continue
            item = {
                "ok": False,
                "series_url": series_url,
                "output": str(series_output),
                "error": str(exc),
            }
            print(f"[CARD FAIL] {series_url} error={exc}", flush=True)

    status = "OK" if item.get("ok") else "FAIL"
    print(
        f"[CARD DONE {absolute_index}/{total_cards}] {status} "
        f"episodes={item.get('episode_count', 0)} "
        f"uploads={item.get('ok_count', 0)}/{item.get('upload_count', 0)} "
        f"title={item.get('series_title', '')}",
        flush=True,
    )
    return absolute_index, item


def run_batch(args):
    status = call_api(args.api_base, args.api_key, "status", {})
    if not status.get("ok"):
        raise RuntimeError(
            "Api128 key/base invalid: "
            + str(status.get("message") or status.get("raw") or status.get("http_status"))
        )

    series_urls = []
    if args.input:
        series_urls.extend(read_urls_from_file(args.input))
    for url in args.url:
        normalized = normalize_series_url(url)
        if normalized:
            series_urls.append(normalized)
    if args.discover_url:
        series_urls.extend(discover_series_urls(args.discover_url, args.discover_pages))
    if args.sitemap_url:
        series_urls.extend(discover_series_urls_from_sitemap(args.sitemap_url))

    deduped = []
    seen = set()
    for url in series_urls:
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    series_urls = deduped

    if args.offset:
        series_urls = series_urls[args.offset:]
    if args.limit:
        series_urls = series_urls[:args.limit]

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / f"batch_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

    print(f"Cards      : {len(series_urls)}", flush=True)
    print(f"Batch size : {args.batch_size}", flush=True)
    print(f"API        : {args.api_base}", flush=True)
    print(f"Output     : {output_dir}", flush=True)

    results_by_index = {}
    for batch_number, batch_urls in chunked(series_urls, args.batch_size):
        print(f"\n[BATCH {batch_number}] cards={len(batch_urls)}", flush=True)
        batch_start = (batch_number - 1) * args.batch_size
        max_workers = max(1, min(args.workers, len(batch_urls)))
        print(f"[WORKERS] {max_workers}", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = []
            for card_index, series_url in enumerate(batch_urls, start=1):
                absolute_index = batch_start + card_index
                futures.append(
                    executor.submit(
                        upload_one_card,
                        args,
                        series_url,
                        absolute_index,
                        len(series_urls),
                        batch_number,
                        card_index,
                        output_dir,
                    )
                )
                if args.sleep_series > 0:
                    time.sleep(args.sleep_series)
            for future in concurrent.futures.as_completed(futures):
                absolute_index, item = future.result()
                results_by_index[absolute_index] = item
                results = [results_by_index[index] for index in sorted(results_by_index)]
                with SUMMARY_LOCK:
                    write_summary(summary_path, args, results)
                done = len(results_by_index)
                percent = round((done / len(series_urls)) * 100, 2) if series_urls else 0
                ok_cards = sum(1 for result in results_by_index.values() if result.get("ok"))
                fail_cards = sum(1 for result in results_by_index.values() if not result.get("ok"))
                print(
                    f"[PROGRESS {done}/{len(series_urls)} {percent}%] "
                    f"ok={ok_cards} fail={fail_cards}",
                    flush=True,
                )

    results = [results_by_index[index] for index in sorted(results_by_index)]
    write_summary(summary_path, args, results)
    print(f"\nSaved batch summary: {summary_path}", flush=True)
    return results


def write_summary(path, args, results):
    payload = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "api_base": args.api_base,
        "dry_run": bool(args.dry_run),
        "batch_size": args.batch_size,
        "workers": args.workers,
        "card_count": len(results),
        "ok_cards": sum(1 for item in results if item.get("ok")),
        "fail_cards": sum(1 for item in results if not item.get("ok")),
        "results": results,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def build_parser():
    parser = argparse.ArgumentParser(description="Upload AnimeDekho series cards in 100-card batches.")
    parser.add_argument("--input", default="", help="Text file with one AnimeDekho series URL per line.")
    parser.add_argument("--url", action="append", default=[], help="One AnimeDekho series URL. Can be repeated.")
    parser.add_argument("--discover-url", default="", help="AnimeDekho listing URL, for example https://animedekho.app/serie/")
    parser.add_argument("--discover-pages", type=int, default=1, help="How many listing pages to scan.")
    parser.add_argument("--sitemap-url", default="", help="Sitemap URL, for example https://animedekho.app/series-sitemap.xml")
    parser.add_argument("--api-base", default=DEFAULT_TEST_API_BASE)
    parser.add_argument("--api-key", default=DEFAULT_API_KEY)
    parser.add_argument("--source-type", default=DEFAULT_SOURCE_TYPE)
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--workers", type=int, default=1, help="How many series cards to upload at the same time.")
    parser.add_argument("--limit", type=int, default=0, help="Max cards to process after discovery/input.")
    parser.add_argument("--offset", type=int, default=0, help="Skip this many cards before processing.")
    parser.add_argument("--sleep", type=float, default=0.05, help="Delay between episode-server uploads.")
    parser.add_argument("--sleep-series", type=float, default=0.5, help="Delay between cards.")
    parser.add_argument("--api-retries", type=int, default=3, help="Retry failed API upload calls this many times.")
    parser.add_argument("--api-timeout", type=int, default=60, help="Seconds before one API upload attempt is treated as failed.")
    parser.add_argument("--api-concurrency", type=int, default=0, help="Max API upload requests in flight in this process. 0 means unlimited.")
    parser.add_argument("--card-retries", type=int, default=3, help="Retry a whole card when page fetch/scan fails.")
    parser.add_argument("--episode-workers", type=int, default=1, help="How many episodes to upload in parallel inside each card.")
    parser.add_argument("--server-workers", type=int, default=1, help="How many servers to upload in parallel inside each episode.")
    parser.add_argument("--legacy-api", action="store_true", help="Use the old save_episode request shape; no bulk/skip flags.")
    parser.add_argument("--no-fallback-embed", action="store_true", help="Skip episodes when provider server links are not found instead of using AnimeDekho embed.")
    parser.add_argument("--replace-animedekho-embed", action="store_true", help="Ask API to replace existing AnimeDekho direct embed rows with provider links.")
    parser.add_argument("--output-dir", default="batch_outputs")
    parser.add_argument("--include-zero", action="store_true")
    parser.add_argument("--single-server", dest="all_servers", action="store_false", help="Only upload preferred main provider.")
    parser.add_argument("--all-servers", dest="all_servers", action="store_true", help="Upload every provider server.")
    parser.add_argument("--coverage-first", action="store_true", help="In all-server mode, stop each episode after the first successful server upload.")
    parser.set_defaults(all_servers=True)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main():
    args = build_parser().parse_args()
    run_batch(args)


if __name__ == "__main__":
    main()
