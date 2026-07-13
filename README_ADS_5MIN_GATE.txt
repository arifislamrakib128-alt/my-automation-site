5 Minute Player Gate Ads

Upload/extract this package in public_html, then import ads_5min_gate_install.sql once from phpMyAdmin.

Admin panel:
Ads & Banner > 5 Minute Player Gate Ads

Use:
- Enable/Disable works like existing ads.
- Ads Code can be a direct ad URL. Direct URL is best for must-open behavior.
- Default URL is the current pop/direct ad endpoint found from the active player ad script.

Behavior:
- Player stays normal. No pay gate and no extra overlay.
- Script ads load on page load like Player Top, so the popunder script is ready before the user clicks play.
- Direct URL ads open on first play/click and video keeps playing.
- Every 5 minutes while the video is playing, the ad code/direct URL is triggered again.
- Movie cards and TV episode pages both use the same setting.
