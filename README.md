# scrap_cantinero

Skript pro stazeni a normalizaci jidelniku Strava.cz do jednoducheho JSON formatu.

## Pozadavky

- Python 3.10+
- `requests`

Instalace zavislosti:

```bash
python -m pip install requests
```

## Pouziti

```bash
python strava_menu.py "https://app.strava.cz/jidelnicky?jidelna=3707"
```

Skript vypisuje JSON na stdout. Nacte take tyto soubory vedle skriptu:

- `strava_blocklist.json` pro zakazana slova
- `strava_others_whitelist.json` pro povolene typy "other"

## Volitelne email notifikace

SMTP a cilovy email lze nastavit pomoci promennych prostredi:

- `STRAVA_NOTIFY_EMAIL`
- `STRAVA_SMTP_HOST`
- `STRAVA_SMTP_PORT`
- `STRAVA_SMTP_USER`
- `STRAVA_SMTP_PASS`
