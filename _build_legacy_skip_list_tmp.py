import json
from pathlib import Path
root = Path.cwd()
manifest = json.loads((root / "animedekho_sitemap_episode_count_latest.json").read_text(encoding="utf-8"))["results"]
legacy_exclude = ("main_test_bulk_embed", "repair_provider_thumb_test2", "main_test_bulk_probe", "legacy_dryrun")
legacy_ok = set()
for p in (root / "batch_outputs").rglob("batch_summary_*.json"):
    if any(part in str(p) for part in legacy_exclude):
        continue
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        continue
    if data.get("api_base") != "https://test.universalmoviezone.xyz/index.php/api128":
        continue
    for result in data.get("results") or []:
        if result.get("ok") and result.get("series_url"):
            legacy_ok.add(result["series_url"])
by_url = {item["url"]: item for item in manifest}
remaining = [item["url"] for item in manifest if item["url"] not in legacy_ok]
remaining.sort(key=lambda url: (int(by_url[url].get("episode_count") or 0), int(by_url[url].get("index") or 0)))
(root / "legacy_ok_cards_latest.txt").write_text("\n".join(sorted(legacy_ok)) + "\n", encoding="utf-8")
(root / "legacy_remaining_cards_latest.txt").write_text("\n".join(remaining) + "\n", encoding="utf-8")
print(json.dumps({
    "total_cards": len(manifest),
    "legacy_ok_cards": len(legacy_ok),
    "legacy_remaining_cards": len(remaining),
    "remaining_file": str(root / "legacy_remaining_cards_latest.txt"),
}, ensure_ascii=False))
