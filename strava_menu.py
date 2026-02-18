#!/usr/bin/env python3

import json
import os
import re
import sys
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from smtplib import SMTP, SMTP_SSL
from urllib.parse import parse_qs, urlparse

import requests

# Základní URL Strava.cz
BASE_URL = "https://app.strava.cz"

# Strava.cz Next.js API endpointy vyžadují Content-Type: text/plain
# (odpovídá výchozímu chování fetch() v prohlížeči s JSON stringem v body).
HEADERS = {
    "Content-Type": "text/plain;charset=UTF-8",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Origin": BASE_URL,
    "Referer": f"{BASE_URL}/jidelnicky",
}

# Pole potřebná z API endpointu s metadaty jídelny
CANTEEN_FIELDS = (
    "V_NAZEV,V_ULICE,V_MESTO,V_PSC,V_TELEFON,V_UCET,V_EMAIL,V_URL,"
    "DATCAS_AKT,VERZE,URLWSDL_S-URL,GPSDELKA,GPSSIRKA,IGN_CERT,TEXT_ANON,LOGO"
)

# Email notifikace o neznámých typech jídel
NOTIFY_EMAIL = os.getenv("STRAVA_NOTIFY_EMAIL", "matyas.mlnarik@seznam.cz")

# Seznam.cz SMTP konfigurace (nastav env proměnné nebo uprav přímo)
SMTP_HOST = os.getenv("STRAVA_SMTP_HOST", "smtp.seznam.cz")
SMTP_PORT = int(os.getenv("STRAVA_SMTP_PORT", "465"))
SMTP_USER = os.getenv("STRAVA_SMTP_USER", "scrap@mlnarik.eu")      # Seznam.cz adresa
SMTP_PASS = os.getenv("STRAVA_SMTP_PASS", "scrapo8520")      # Heslo k Seznam.cz účtu

# Cesta k JSON souboru se zakázanými slovy
# Struktura: ["Svačina", "MŠ", "bageta", ...]
BLOCKLIST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "strava_blocklist.json")

# Cesta k JSON souboru s povolenými "other" typy (bez email notifikace)<
# Struktura: ["Sezona", "Special", ...]
OTHERS_WHITELIST_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "strava_others_whitelist.json",
)


def _load_blocklist() -> list[str]:
    """Načte seznam zakázaných slov z JSON souboru.
    
    Pokud soubor neexistuje, vytvoří prázdný a vrátí [].
    """
    if not os.path.exists(BLOCKLIST_PATH):
        # Vytvořit prázdný blocklist při prvním běhu
        with open(BLOCKLIST_PATH, "w", encoding="utf-8") as f:
            json.dump([], f, ensure_ascii=False, indent=2)
        return []
    # Načíst existující blocklist
    with open(BLOCKLIST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _is_blocked(text: str, blocklist: list[str]) -> bool:
    """Vrátí True pokud text obsahuje některé ze zakázaných slov (case-insensitive)."""
    # Porovnání bez ohledu na velikost písmen
    text_lower = text.lower()
    return any(word.lower() in text_lower for word in blocklist)


def _load_others_whitelist() -> list[str]:
    """Načte seznam povolených "other" typů z JSON souboru.

    Pokud soubor neexistuje, vytvoří prázdný a vrátí [].
    """
    if not os.path.exists(OTHERS_WHITELIST_PATH):
        # Vytvořit prázdný whitelist při prvním běhu
        with open(OTHERS_WHITELIST_PATH, "w", encoding="utf-8") as f:
            json.dump([], f, ensure_ascii=False, indent=2)
        return []
    # Načíst existující whitelist
    with open(OTHERS_WHITELIST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _post_api(endpoint: str, payload: dict) -> dict | list:
    """Pošle POST požadavek na Strava.cz API endpoint.

    API očekává JSON body jako plain-text string
    (Content-Type: text/plain), ne application/json.
    """
    # Složit URL a poslat request
    url = f"{BASE_URL}{endpoint}"
    resp = requests.post(url, data=json.dumps(payload), headers=HEADERS, timeout=30)
    data = resp.json()
    if isinstance(data, dict) and data.get("state") == "error":
        # Přepsat chybu API do výjimky
        raise RuntimeError(
            f"API chyba (endpoint={endpoint}, "
            f"kód={data.get('number')}): {data.get('message')}"
        )
    return data


def _parse_canteen_id(url: str) -> str:
    """Extrahuje parametr 'jidelna' z URL adresy Strava.cz."""
    # Rozparsovat URL a vybrat parametr jidelna
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    ids = params.get("jidelna")
    if not ids:
        # Bez parametru nelze pokračovat
        raise ValueError(
            f"URL neobsahuje parametr 'jidelna': {url}"
        )
    return ids[0]


def _get_canteen_meta(canteen_id: str) -> dict:
    """Stáhne metadata jídelny (název, WSDL URL, cert flag, …)."""
    # Metadata jsou potřeba kvůli s5url a ignoreCert
    return _post_api("/api/s4Polozky", {
        "cislo": canteen_id,
        "lang": "CZ",
        "polozky": CANTEEN_FIELDS,
    })


def _get_raw_menu(canteen_id: str, s5url: str, ignore_cert: bool) -> list:
    """Stáhne surová data jídelníčku z endpointu jidelnicky."""
    # S5 URL a flag ignoreCert přichází z metadat jídelny
    return _post_api("/api/jidelnicky", {
        "cislo": canteen_id,
        "s5url": s5url,
        "lang": "CZ",
        "ignoreCert": ignore_cert,
    })


def _classify_meal_type(druh_popis: str) -> str:
    """Namapuje český název kategorie jídla na anglický typ.

    Pravidla (aplikována v pořadí, bez ohledu na velikost písmen):
        "Snídaně"  → "breakfast"
        "Polévka"  → "soup"
        "Oběd"     → "lunch"
        "Večeře"   → "dinner"
        cokoliv jiného → "other"
    """
    # Normalizovat text pro porovnání
    label = druh_popis.strip().lower()
    if "snídaně" in label or "snídaně" in label:
        return "breakfast"
    if "polévka" in label or "polevka" in label:
        return "soup"
    if "oběd" in label or "obed" in label:
        return "lunch"
    if "večeře" in label or "vecere" in label:
        return "dinner"
    return "other"


def _format_date(raw_date: str) -> str:
    """Převede 'DD.MM.YYYY' → 'YYYY-MM-DD'."""
    # Převod data do ISO formátu
    return datetime.strptime(raw_date.strip(), "%d.%m.%Y").strftime("%Y-%m-%d")


def _extract_allergens(item: dict) -> list[str]:
    """Vrátí seznam kódů alergenů jako stringy (např. ['01', '03'])."""
    # Seznam alergenů je pole dvojic, bereme první prvek
    allergens = item.get("alergeny", [])
    if not allergens:
        return []
    return [pair[0].strip() for pair in allergens if pair and pair[0].strip()]


def _send_unknown_types_notification(unknown_types: set[str], canteen_id: str) -> None:
    """Pošle notifikaci o neznámých typech jídel.
    
    Pokud je nastavena env proměnná STRAVA_NOTIFY_EMAIL, pošle email.
    Jinak vypíše varování do stderr.
    """
    if not unknown_types:
        # Nic k hlášení
        return
    
    message = (
        f"⚠️  Nalezeny neznámé typy jídel v jídelně {canteen_id}:\n"
        f"\n".join(f"  - {t}" for t in sorted(unknown_types)) + "\n\n"
        f"Přidej je do _classify_meal_type() pro správnou kategorizaci."
    )
    
    # Vypsat do stderr
    print(f"\n{message}\n", file=sys.stderr)
    
    # Poslat email, pokud je nakonfigurován SMTP
    if NOTIFY_EMAIL and SMTP_USER and SMTP_PASS:
        try:
            # Sestavit zprávu
            msg = MIMEText(message, "plain", "utf-8")
            msg["Subject"] = f"Strava.cz: Neznámé typy jídel ({canteen_id})"
            msg["From"] = SMTP_USER
            msg["To"] = NOTIFY_EMAIL
            
            if SMTP_PORT == 465:
                # SSL připojení
                with SMTP_SSL(SMTP_HOST, SMTP_PORT) as smtp:
                    smtp.login(SMTP_USER, SMTP_PASS)
                    smtp.send_message(msg)
            else:
                # STARTTLS připojení
                with SMTP(SMTP_HOST, SMTP_PORT) as smtp:
                    smtp.starttls()
                    smtp.login(SMTP_USER, SMTP_PASS)
                    smtp.send_message(msg)
            # Lognout úspěch
            print(f"Email odeslán na {NOTIFY_EMAIL}", file=sys.stderr)
        except Exception as e:
            # Lognout chybu odeslání
            print(f"Chyba při odesílání emailu: {e}", file=sys.stderr)
    elif NOTIFY_EMAIL and (not SMTP_USER or not SMTP_PASS):
        # Chybí přihlašovací údaje
        print(
            "Email neodeslán - nastav STRAVA_SMTP_USER a STRAVA_SMTP_PASS.",
            file=sys.stderr,
        )


def get_menu(url: str) -> list[dict]:
    """Hlavní vstupní bod: stáhne a vrátí strukturovaný jídelníček.

    Parametry
    ---------
    url : str
        URL adresa jídelníčku na Strava.cz, např.
        ``https://app.strava.cz/jidelnicky?jidelna=4247``

    Vrací
    -----
    list[dict]
        Seznam objektů reprezentujících dny, každý s klíči ``date`` a ``items``.
        Příklad::

            [
              {
                "date": "2026-02-18",
                "items": [
                  {"name": "Název jídla", "type": "lunch", "allergens": ["01"]},
                  ...
                ]
              },
              ...
            ]
    """
    # Z URL získat ID jídelny
    canteen_id = _parse_canteen_id(url)

    # Krok 1 – Získat metadata jídelny (potřebujeme s5url / ignoreCert)
    # Metadata jídelny
    meta = _get_canteen_meta(canteen_id)
    s5url = meta.get("urlwsdl_s", [""])[0]
    ignore_cert = meta.get("ign_cert", ["N"])[0] == "A"

    # Krok 2 – Stáhnout surová data jídelníčku
    # Surová data jídelníčku
    raw = _get_raw_menu(canteen_id, s5url, ignore_cert)

    # Odpověď je pole: [tables_dict, text_anon?, objednavkyOdDo?]
    # Normalizace výstupu API
    tables = raw[0] if isinstance(raw, list) else raw

    # Vypočítat rozsah aktuálního týdne (pondělí - pátek)
    # Časové okno: aktuální pracovní týden
    today = datetime.now().date()
    # Najít pondělí tohoto týdne
    current_monday = today - timedelta(days=today.weekday())
    current_friday = current_monday + timedelta(days=4)

    # Krok 3 – Transformovat do cílové struktury
    # Výsledná struktura a sběr neznámých typů
    result: list[dict] = []
    unknown_types: set[str] = set()  # Sbírat neznámé typy pro notifikaci
    
    # Načíst filtry z JSON souborů
    blocklist = _load_blocklist()
    others_whitelist = _load_others_whitelist()

    for _table_key, meals in tables.items():
        if not meals:
            # Prázdné tabulky přeskočit
            continue

        # Datum dne v ISO formátu
        date_str = _format_date(meals[0]["datum"])
        date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()
        
        # Přeskočit víkendové dny (sobota=5, neděle=6)
        if date_obj.weekday() >= 5:
            # Přeskočit víkend
            continue
        
        # Filtrovat pouze dny aktuálního týdne (pondělí - pátek)
        if not (current_monday <= date_obj <= current_friday):
            # Přeskočit dny mimo aktuální týden
            continue
        
        # Seznam jídel v daný den
        items = []
        for meal in meals:
            name = meal.get("nazev", "").strip()
            if not name or name == "-":
            # Vynechat prázdné položky
                continue  # přeskočit zástupné/prázdné položky

            druh_popis = meal.get("druh_popis", "").strip()
            
            # Přeskočit jídla obsahující zakázaná slova (v názvu nebo kategorii)
            if _is_blocked(name, blocklist) or _is_blocked(druh_popis, blocklist):
                # Přeskočit zakázaná jídla
                continue
            
            # Namapovat typ jídla
            meal_type = _classify_meal_type(druh_popis)
            
            # Zaznamenat neznámé typy (mimo whitelist)
            if meal_type == "other" and druh_popis and druh_popis not in others_whitelist:
                # Sbírat neznámé typy k notifikaci
                unknown_types.add(druh_popis)
            
            # Sestavit položku výstupu
            items.append({
                "name": name,
                "type": meal_type,
                "allergens": _extract_allergens(meal),
            })

        # Přidat den do výsledku
        result.append({"date": date_str, "items": items})
    
    # Odeslat notifikaci o neznámých typech
    # Odeslat notifikaci o neznámých typech
    _send_unknown_types_notification(unknown_types, canteen_id)

    return result


# ---------------------------------------------------------------------------
# Příkazová řádka
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # CLI vstup
    if len(sys.argv) != 2:
        print(f"Použití: {sys.argv[0]} <strava_url>", file=sys.stderr)
        print(
            '  např. python strava_menu.py '
            '"https://app.strava.cz/jidelnicky?jidelna=3707"',
            file=sys.stderr,
        )
        sys.exit(1)

    # Načíst menu a vypsat JSON
    menu = get_menu(sys.argv[1])
    print(json.dumps(menu, indent=2, ensure_ascii=False))
