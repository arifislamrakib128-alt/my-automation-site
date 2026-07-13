import argparse
import concurrent.futures
import ctypes
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from animedekho_series_uploader import (
    DEFAULT_API_KEY,
    DEFAULT_SOURCE_TYPE,
    DEFAULT_USER_AGENT,
    choose_preferred_server,
    collect_episode_jobs,
    parse_episode_server_options,
    resolve_provider_url,
)
from main_test_auto_retry import build_audit


DEFAULT_TEST_API_BASE = "https://test.universalmoviezone.xyz/index.php/api128"
PROGRESS_LOCK = threading.Lock()


def safe_slug(series_url):
    match = re.search(r"/serie/([^/]+)/?$", series_url, re.IGNORECASE)
    slug = match.group(1) if match else "series"
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).strip("-") or "series"


def read_urls(path):
    urls = []
    seen = set()
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        if clean not in seen:
            seen.add(clean)
            urls.append(clean)
    return urls


def chunked(items, size):
    size = max(1, int(size or 1))
    for index in range(0, len(items), size):
        yield index // size + 1, items[index:index + size]


def format_duration(seconds):
    if seconds is None:
        return "unknown"
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def write_json_atomic(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def post_json(api_base, api_key, endpoint, payload, timeout):
    url = api_base.rstrip("/") + "/" + endpoint.lstrip("/")
    separator = "&" if "?" in url else "?"
    url = url + separator + "key=" + urllib.parse.quote(str(api_key))
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    except Exception as exc:
        return {
            "ok": False,
            "message": f"{type(exc).__name__}: {exc}",
            "http_status": 0,
            "url": url,
        }
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = parse_noisy_json_response(text)
    data["http_status"] = status
    data["url"] = url
    return data


def parse_noisy_json_response(text):
    decoder = json.JSONDecoder()
    starts = []
    for marker in ('{"ok"', '{"status"', "{"):
        index = text.find(marker)
        if index >= 0:
            starts.append(index)
    last_brace = text.rfind("{")
    if last_brace >= 0:
        starts.append(last_brace)
    for start in sorted(set(starts)):
        candidate = text[start:].lstrip()
        try:
            data, _ = decoder.raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            if start > 0:
                data["warning_prefix"] = text[:start][:500]
            return data
    return {"ok": False, "raw": text[:2000]}


def post_json_with_retries(api_base, api_key, endpoint, payload, attempts, timeout, retry_note):
    attempts = max(1, int(attempts or 1))
    last = {}
    for attempt in range(1, attempts + 1):
        result = post_json(api_base, api_key, endpoint, payload, timeout)
        last = result
        status = int(result.get("http_status") or 0)
        if status in (200, 207) and "results" in result:
            if attempt > 1:
                result["retry_attempt"] = attempt
            return result
        if status in (400, 401, 403, 404, 413):
            return result
        if attempt < attempts:
            print(
                f"[BULK RETRY {attempt + 1}/{attempts}] {retry_note} "
                f"http={status} message={str(result.get('message') or result.get('raw') or '')[:160]}",
                flush=True,
            )
            time.sleep(min(30, 3 * attempt))
    return last


class Progress:
    def __init__(self, args, audit_counts, total_cards, total_expected, latest_json, state_path):
        self.args = args
        self.audit_counts = dict(audit_counts or {})
        self.total_cards = int(total_cards or 0)
        self.total_expected = int(total_expected or 0)
        self.latest_json = Path(latest_json)
        self.state_path = Path(state_path)
        self.started_at = datetime.now()
        self.cards_started = 0
        self.cards_done = 0
        self.cards_ok = 0
        self.cards_fail = 0
        self.ok_uploads = 0
        self.fail_uploads = 0
        self.retry_lines = 0
        self.running = {}
        self.latest_ok = []
        self.latest_fail = []
        self.latest_done_ok = []
        self.latest_done_fail = []
        self.uploader_pid = os.getpid()

    def note_start(self, absolute_index, series_url, title="", expected_episodes=0):
        with PROGRESS_LOCK:
            self.cards_started += 1
            self.running[absolute_index] = {
                "card_index": absolute_index,
                "url": series_url,
                "title": title or safe_slug(series_url).replace("-", " ").title(),
                "expected_episodes": int(expected_episodes or 0),
            }
            self.write_locked()

    def note_retry(self):
        with PROGRESS_LOCK:
            self.retry_lines += 1
            self.write_locked()

    def note_done(self, absolute_index, result):
        with PROGRESS_LOCK:
            self.cards_done += 1
            if result.get("ok"):
                self.cards_ok += 1
                self.latest_done_ok.append(
                    {
                        "card_index": absolute_index,
                        "status": "OK",
                        "title": result.get("series_title", ""),
                    }
                )
            else:
                self.cards_fail += 1
                self.latest_done_fail.append(
                    {
                        "card_index": absolute_index,
                        "status": "FAIL",
                        "title": result.get("series_title", ""),
                    }
                )
            self.ok_uploads += int(result.get("ok_count") or 0)
            self.fail_uploads += int(result.get("fail_count") or 0)
            self.running.pop(absolute_index, None)
            line = (
                f"[BULK CARD DONE {absolute_index}/{self.total_cards}] "
                f"{'OK' if result.get('ok') else 'FAIL'} "
                f"episodes={result.get('episode_count', 0)} "
                f"ok={result.get('ok_count', 0)} fail={result.get('fail_count', 0)} "
                f"title={result.get('series_title', '')}"
            )
            if result.get("ok"):
                self.latest_ok.append(line)
                self.latest_ok = self.latest_ok[-12:]
            else:
                self.latest_fail.append(line)
                self.latest_fail = self.latest_fail[-12:]
            self.write_locked()

    def build_payload_locked(self):
        elapsed_seconds = max(1, int((datetime.now() - self.started_at).total_seconds()))
        elapsed_minutes = elapsed_seconds / 60
        cards_per_min = round(self.cards_done / elapsed_minutes, 3)
        ok_per_min = round(self.ok_uploads / elapsed_minutes, 3)
        remaining_in_pass = max(0, self.total_cards - self.cards_done)
        eta_current = int((remaining_in_pass / cards_per_min) * 60) if cards_per_min > 0 else None
        start_ok_cards = int(self.audit_counts.get("main_ok_cards") or 0)
        full_total = int(self.audit_counts.get("total_cards") or 0)
        projected_ok = min(full_total, start_ok_cards + self.cards_ok) if full_total else self.cards_ok
        projected_remaining = max(0, full_total - projected_ok) if full_total else remaining_in_pass
        remaining_expected_start = int(self.audit_counts.get("main_remaining_expected_episodes") or 0)
        remaining_expected = max(0, remaining_expected_start - self.ok_uploads)
        eta_audit = int((projected_remaining / cards_per_min) * 60) if cards_per_min > 0 else None
        eta_episodes = int((remaining_expected / ok_per_min) * 60) if ok_per_min > 0 else None
        percent = round((projected_ok / full_total) * 100, 2) if full_total else 0
        state = {
            "mode": getattr(self.args, "tag", "main_test_bulk_embed"),
            "workers": int(getattr(self.args, "workers", 0) or 0),
            "episode_workers": 0,
            "api_concurrency": int(getattr(self.args, "api_concurrency", 0) or 0),
            "batch_items": int(getattr(self.args, "batch_items", 0) or 0),
            "shutdown_when_complete": bool(getattr(self.args, "shutdown_when_complete", False)),
            "uploader_pid": self.uploader_pid,
            "started_at": self.started_at.isoformat(timespec="seconds"),
        }
        return {
            "created_at": self.started_at.isoformat(timespec="seconds"),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "mode": "bulk_embed",
            "uploader_pid": self.uploader_pid,
            "supervisor_pid": 0,
            "shutdown_when_complete_armed": bool(getattr(self.args, "shutdown_when_complete", False)),
            "chain_state": state,
            "audit": {
                "path": "",
                "total_cards": full_total,
                "ok_cards": projected_ok,
                "remaining_cards": projected_remaining,
                "percent": percent,
                "total_expected_episodes": int(self.audit_counts.get("total_expected_episodes") or 0),
                "ok_expected_episodes": int(self.audit_counts.get("main_ok_expected_episodes") or 0) + self.ok_uploads,
                "remaining_expected_episodes": remaining_expected,
            },
            "upload": {
                "log": str(getattr(self.args, "stdout_log", "")),
                "total_cards_in_run": self.total_cards,
                "cards_started": self.cards_started,
                "cards_done": self.cards_done,
                "cards_done_ok": self.cards_ok,
                "cards_done_fail": self.cards_fail,
                "cards_in_flight": len(self.running),
                "ok_upload_lines": self.ok_uploads,
                "fail_upload_lines": self.fail_uploads,
                "retry_lines": self.retry_lines,
                "run_done_percent": round((self.cards_done / self.total_cards) * 100, 2) if self.total_cards else 0,
                "latest_ok_uploads": self.latest_ok[-12:],
                "latest_fail_uploads": self.latest_fail[-12:],
                "latest_done_ok": self.latest_done_ok[-10:],
                "latest_done_fail": self.latest_done_fail[-10:],
                "running_cards": list(self.running.values())[:40],
            },
            "performance": {
                "started_at": self.started_at.isoformat(timespec="seconds"),
                "elapsed_seconds": elapsed_seconds,
                "elapsed_text": format_duration(elapsed_seconds),
                "cards_done_per_min": cards_per_min,
                "ok_uploads_per_min": ok_per_min,
                "fail_uploads_per_min": round(self.fail_uploads / elapsed_minutes, 3),
                "retry_lines_per_min": round(self.retry_lines / elapsed_minutes, 3),
                "eta_current_pass_seconds": eta_current,
                "eta_current_pass_text": format_duration(eta_current),
                "eta_audit_pass_seconds": eta_audit,
                "eta_audit_pass_text": format_duration(eta_audit),
                "eta_remaining_episodes_seconds": eta_episodes,
                "eta_remaining_episodes_text": format_duration(eta_episodes),
                "eta_note": "Bulk embed mode: one API request can save many episode links.",
            },
        }

    def write_locked(self):
        payload = self.build_payload_locked()
        write_json_atomic(self.latest_json, payload)
        write_json_atomic(self.state_path, payload["chain_state"])


def build_items(series_url, source_type, server_name, link_mode, preferred_servers):
    tmdb_id, series_title, jobs, skipped = collect_episode_jobs(series_url)
    items = []
    for job in jobs:
        video_url = job.get("embed_url") or job.get("source_url")
        item_server_name = server_name
        if link_mode == "provider":
            try:
                servers = parse_episode_server_options(job["source_url"])
                chosen = choose_preferred_server(servers, preferred_servers)
                if chosen:
                    resolved_url = resolve_provider_url(chosen["url"], job["source_url"])
                    video_url = resolved_url or chosen["url"]
                    item_server_name = chosen.get("name") or server_name
                elif int(job.get("tmdb_id") or 0) < 1 and job.get("source_url"):
                    video_url = job["source_url"]
                    item_server_name = "AnimeDekho"
            except Exception as exc:
                skipped.append({
                    "url": job.get("source_url", ""),
                    "season": job.get("season"),
                    "episode": job.get("episode"),
                    "reason": f"provider resolve failed: {exc}",
                })
                if int(job.get("tmdb_id") or 0) < 1 and job.get("source_url"):
                    video_url = job["source_url"]
                    item_server_name = "AnimeDekho"
        elif int(job.get("tmdb_id") or 0) < 1 and job.get("source_url"):
            video_url = job["source_url"]
            item_server_name = "AnimeDekho"
        item = {
            "q": series_title,
            "title": series_title,
            "season": int(job["season"]),
            "episode": int(job["episode"]),
            "video_url": video_url,
            "source_type": source_type,
            "server_name": item_server_name,
        }
        if int(tmdb_id or 0) > 0:
            item["tmdb_id"] = int(tmdb_id)
        items.append(item)
    return tmdb_id, series_title, jobs, skipped, items


def upload_card(args, api_semaphore, progress, series_url, absolute_index, total_cards, output_dir):
    started = time.time()
    slug = safe_slug(series_url)
    output_path = Path(output_dir) / f"{absolute_index:04d}_{slug}.json"
    print(f"\n[BULK CARD {absolute_index}/{total_cards}] {series_url}", flush=True)
    try:
        tmdb_id, series_title, jobs, skipped, items = build_items(
            series_url,
            args.source_type,
            args.server_name,
            args.link_mode,
            args.preferred_server,
        )
        progress.note_start(absolute_index, series_url, series_title, len(jobs))
        print(
            f"[BULK SCAN {absolute_index}/{total_cards}] title={series_title} "
            f"tmdb={tmdb_id} episodes={len(items)} skipped={len(skipped)}",
            flush=True,
        )
        if not items:
            raise RuntimeError("no episode items found")

        results = []
        ok_count = 0
        fail_count = 0
        for chunk_index, chunk in chunked(items, args.batch_items):
            payload = {
                "max_items": args.batch_items,
                "source_type": args.source_type,
                "server_name": args.server_name,
                "repair_card_media": True,
                "items": chunk,
            }
            note = f"card={absolute_index} chunk={chunk_index} items={len(chunk)}"
            with api_semaphore:
                response = post_json_with_retries(
                    args.api_base,
                    args.api_key,
                    "save_episode_links_bulk",
                    payload,
                    args.api_retries,
                    args.api_timeout,
                    note,
                )
            status = int(response.get("http_status") or 0)
            chunk_results = response.get("results") if isinstance(response.get("results"), list) else []
            if chunk_results:
                chunk_ok = sum(1 for item in chunk_results if item.get("ok"))
                chunk_fail = len(chunk_results) - chunk_ok
            else:
                chunk_ok = int(response.get("ok_count") or 0)
                chunk_fail = len(chunk) if not response.get("ok") else max(0, len(chunk) - chunk_ok)
                chunk_results = [
                    {
                        "ok": False,
                        "season": item.get("season"),
                        "episode": item.get("episode"),
                        "message": response.get("message") or response.get("raw") or f"http={status}",
                    }
                    for item in chunk
                ]
            ok_count += chunk_ok
            fail_count += chunk_fail
            results.extend(chunk_results)
            print(
                f"[BULK CHUNK {absolute_index}/{total_cards}.{chunk_index}] "
                f"http={status} items={len(chunk)} ok={chunk_ok} fail={chunk_fail}",
                flush=True,
            )
            if not (status in (200, 207) and chunk_results):
                break

        card_ok = fail_count == 0 and ok_count >= len(items)
        item = {
            "ok": card_ok,
            "series_url": series_url,
            "series_title": series_title,
            "tmdb_id": tmdb_id,
            "output": str(output_path),
            "episode_count": len(items),
            "episode_ok_count": ok_count,
            "episode_expected_count": len(items),
            "upload_count": len(items),
            "ok_count": ok_count,
            "fail_count": fail_count,
            "skipped": skipped,
            "results": results,
            "elapsed_seconds": round(time.time() - started, 2),
        }
    except Exception as exc:
        item = {
            "ok": False,
            "series_url": series_url,
            "series_title": "",
            "output": str(output_path),
            "episode_count": 0,
            "episode_ok_count": 0,
            "episode_expected_count": 0,
            "upload_count": 0,
            "ok_count": 0,
            "fail_count": 1,
            "error": str(exc),
            "elapsed_seconds": round(time.time() - started, 2),
        }
        print(f"[BULK CARD FAIL] {series_url} error={exc}", flush=True)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(item, indent=2, ensure_ascii=False), encoding="utf-8")
    status = "OK" if item.get("ok") else "FAIL"
    print(
        f"[BULK CARD DONE {absolute_index}/{total_cards}] {status} "
        f"episodes={item.get('episode_count', 0)} "
        f"ok={item.get('ok_count', 0)} fail={item.get('fail_count', 0)} "
        f"seconds={item.get('elapsed_seconds', 0)} title={item.get('series_title', '')}",
        flush=True,
    )
    progress.note_done(absolute_index, item)
    return absolute_index, item


def process_pass(args, pass_number, audit, urls):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(args.workdir) / "batch_outputs" / f"{args.tag}_pass{pass_number}_{stamp}"
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / f"batch_summary_{stamp}.json"
    if args.max_cards:
        urls = urls[: args.max_cards]
    total_cards = len(urls)
    manifest_counts = audit.get("counts", {})
    total_expected = int(manifest_counts.get("main_remaining_expected_episodes") or 0)
    progress = Progress(
        args,
        manifest_counts,
        total_cards,
        total_expected,
        args.latest_json,
        args.state_path,
    )
    progress.write_locked()

    print(f"Bulk embed pass : {pass_number}", flush=True)
    print(f"Cards           : {total_cards}", flush=True)
    print(f"Workers         : {args.workers}", flush=True)
    print(f"API gate        : {args.api_concurrency}", flush=True)
    print(f"Batch items     : {args.batch_items}", flush=True)
    print(f"API             : {args.api_base}", flush=True)
    print(f"Output          : {output_dir}", flush=True)

    api_semaphore = threading.BoundedSemaphore(max(1, int(args.api_concurrency or 1)))
    results_by_index = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(args.workers, total_cards or 1))) as executor:
        futures = [
            executor.submit(
                upload_card,
                args,
                api_semaphore,
                progress,
                series_url,
                index,
                total_cards,
                output_dir,
            )
            for index, series_url in enumerate(urls, start=1)
        ]
        for future in concurrent.futures.as_completed(futures):
            index, item = future.result()
            results_by_index[index] = item
            partial_summary = {
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "api_base": args.api_base,
                "mode": "bulk_embed",
                "pass_number": pass_number,
                "card_count": total_cards,
                "workers": args.workers,
                "api_concurrency": args.api_concurrency,
                "batch_items": args.batch_items,
                "ok_cards": sum(1 for value in results_by_index.values() if value.get("ok")),
                "fail_cards": sum(1 for value in results_by_index.values() if not value.get("ok")),
                "results": [results_by_index[key] for key in sorted(results_by_index)],
            }
            summary_path.write_text(json.dumps(partial_summary, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "api_base": args.api_base,
        "mode": "bulk_embed",
        "pass_number": pass_number,
        "card_count": total_cards,
        "workers": args.workers,
        "api_concurrency": args.api_concurrency,
        "batch_items": args.batch_items,
        "ok_cards": sum(1 for value in results_by_index.values() if value.get("ok")),
        "fail_cards": sum(1 for value in results_by_index.values() if not value.get("ok")),
        "results": [results_by_index[key] for key in sorted(results_by_index)],
    }
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved summary   : {summary_path}", flush=True)
    return summary


def request_shutdown(delay_seconds, reason):
    subprocess.run(
        ["shutdown", "/s", "/t", str(max(0, int(delay_seconds or 0))), "/c", reason[:500]],
        capture_output=True,
        text=True,
        timeout=20,
    )


def is_process_running(pid):
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description="Fast bulk embed uploader for AnimeDekho cards.")
    parser.add_argument("--workdir", default=str(Path.cwd()))
    parser.add_argument("--input", default="")
    parser.add_argument("--api-base", default=DEFAULT_TEST_API_BASE)
    parser.add_argument("--api-key", default=DEFAULT_API_KEY)
    parser.add_argument("--source-type", default=DEFAULT_SOURCE_TYPE)
    parser.add_argument("--server-name", default="AnimeDekho")
    parser.add_argument("--link-mode", choices=["provider", "animedekho"], default="provider")
    parser.add_argument(
        "--preferred-server",
        action="append",
        default=["HydraX", "VidStream", "Vidmoly", "VidCloud"],
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--api-concurrency", type=int, default=2)
    parser.add_argument("--batch-items", type=int, default=300)
    parser.add_argument("--api-timeout", type=int, default=120)
    parser.add_argument("--api-retries", type=int, default=4)
    parser.add_argument("--max-cards", type=int, default=0)
    parser.add_argument("--max-passes", type=int, default=1, help="0 means keep going until all cards are OK.")
    parser.add_argument("--poll-seconds", type=int, default=20)
    parser.add_argument("--shutdown-when-complete", action="store_true")
    parser.add_argument("--shutdown-delay", type=int, default=120)
    parser.add_argument("--tag", default="main_test_bulk_embed")
    parser.add_argument("--latest-json", default="")
    parser.add_argument("--state-path", default="")
    parser.add_argument("--stdout-log", default="")
    args = parser.parse_args()

    workdir = Path(args.workdir)
    args.workdir = str(workdir)
    if not args.latest_json:
        args.latest_json = str(workdir / "main_test_live_progress_latest.json")
    if not args.state_path:
        args.state_path = str(workdir / "upload_chain_state_latest.json")

    pass_number = 1
    while args.max_passes == 0 or pass_number <= args.max_passes:
        audit = build_audit(workdir)
        counts = audit.get("counts", {})
        if args.input:
            urls = read_urls(args.input)
        else:
            urls = read_urls(audit["remaining"])
        if not urls:
            print("All cards complete; no remaining URLs.", flush=True)
            if args.shutdown_when_complete:
                print(f"Shutdown requested after {args.shutdown_delay}s.", flush=True)
                request_shutdown(args.shutdown_delay, "AnimeDekho bulk upload complete. Laptop will shut down.")
            break
        print(
            f"AUDIT pass={pass_number} total={counts.get('total_cards')} "
            f"ok={counts.get('main_ok_cards')} remaining={counts.get('main_remaining_cards')} "
            f"remaining_episodes={counts.get('main_remaining_expected_episodes')}",
            flush=True,
        )
        process_pass(args, pass_number, audit, urls)
        if args.input or args.max_cards:
            break
        time.sleep(max(0, int(args.poll_seconds or 0)))
        pass_number += 1


if __name__ == "__main__":
    main()
