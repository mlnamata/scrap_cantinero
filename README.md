# scrap_cantinero

Scrape and normalize Strava.cz canteen menus into a simple JSON structure.

## Requirements

- Python 3.10+
- `requests`

Install deps:

```bash
python -m pip install requests
```

## Usage

```bash
python strava_menu.py "https://app.strava.cz/jidelnicky?jidelna=3707"
```

The script outputs JSON to stdout. It also reads these files next to the script:

- `strava_blocklist.json` for blocked words
- `strava_others_whitelist.json` for allowed "other" meal types

## Optional email notifications

You can configure SMTP and notification email via environment variables:

- `STRAVA_NOTIFY_EMAIL`
- `STRAVA_SMTP_HOST`
- `STRAVA_SMTP_PORT`
- `STRAVA_SMTP_USER`
- `STRAVA_SMTP_PASS`
