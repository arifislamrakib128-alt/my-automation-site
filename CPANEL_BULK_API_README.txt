AnimeDekho bulk embed API package

Upload/unzip target:
- Upload the ZIP to your cPanel site root, usually public_html.
- Extract it there so these files replace/update:
  application/controllers/Api128.php
  application/config/routes.php

New endpoint:
- https://YOUR-SITE/index.php/api128/save_episode_links_bulk
- Alias route: https://YOUR-SITE/air128/save_episode_links_bulk

What it does:
- Accepts many episode embed links in one request.
- If the anime card already exists, it places/updates the episode embed link.
- If the anime card does not exist and tmdb_id or title/q is provided, it creates the card from TMDB first.
- It skips thumbnail/poster/episode image downloads in bulk mode for speed.

Example JSON:
{
  "key": "rkb128",
  "max_items": 300,
  "tmdb_id": 86031,
  "q": "Dr. Stone",
  "source_type": "embed",
  "server_name": "HydraX",
  "items": [
    {"season": 1, "episode": 1, "video_url": "https://example.com/embed/1"},
    {"season": 1, "episode": 2, "video_url": "https://example.com/embed/2"}
  ]
}

Speed note:
- Start with 100-300 links per request.
- On cPanel, this avoids opening 100-300 PHP entry processes.
- Missing cards are slower only the first time because TMDB details are fetched once per card.
