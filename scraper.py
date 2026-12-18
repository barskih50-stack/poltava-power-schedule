import html
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Kyiv")
QUEUE = os.environ.get("QUEUE", "5.1").strip()

ROOT = Path(__file__).resolve().parent
DASHBOARD_PATH = ROOT / "dashboard.json"
SCHEDULE_PATH = ROOT / "schedule.json"

# Відкриті джерела (підставляйте/додавайте актуальні URL за потреби).
# Підтримуються плейсхолдери {iso_date} (YYYY-MM-DD) та {dot_date} (DD.MM.YYYY).
SOURCES = [
    {
        "name": "poe_official",
        "priority": 1,
        "urls": [
            "https://www.poe.pl.ua/disconnections/",
            "https://www.poe.pl.ua/",
        ],
    },
    {
        "name": "poltava_svitlo_vnlab",
        "priority": 2,
        "urls": [
            "https://poltava-svitlo.vnlab-apps.org/cherga-5-1",
            "https://poltava-svitlo.vnlab-apps.org/",
        ],
    },
    {
        "name": "bezsvitla_poltava",
        "priority": 3,
        "urls": [
            "https://bezsvitla.com.ua/poltavska-oblast/cherha-5-1/grafik-na-{iso_date}",
            "https://bezsvitla.com.ua/poltavska-oblast/cherha-5-1",
            "https://bezsvitla.com.ua/novyny-oblenergo",
        ],
    },
    {
        "name": "yasno_or_mirrors_env",
        "priority": 4,
        "urls": [
            u.strip()
            for u in os.environ.get("EXTRA_SCHEDULE_URLS", "").split(",")
            if u.strip()
        ],
    },
]

TIME_RANGE_RE = re.compile(
    r"\b([01]?\d|2[0-3]):([0-5]\d)\s*[-–—−~до]+\s*([01]?\d|2[0-4]):([0-5]\d)\b",
    flags=re.IGNORECASE,
)


def fetch_url(url: str, timeout: int = 20) -> str:
    sep = "&" if "?" in url else "?"
    busted = f"{url}{sep}_t={int(datetime.now(TZ).timestamp())}"
    req = urllib.request.Request(
        busted,
        headers={
            "User-Agent": "Mozilla/5.0 PoltavaScheduleBot/1.0",
            "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.8",
            "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    text = raw.decode("utf-8", errors="ignore")

    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return text

    text = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<(br|hr|tr|li|p|div|h[1-6]|td|th)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def normalize_intervals(text: str) -> list[str]:
    result = []
    for h1, m1, h2, m2 in TIME_RANGE_RE.findall(text):
        h1_i, h2_i = int(h1), int(h2)
        if h1_i > 23 or h2_i > 24 or (h2_i == 24 and m2 != "00"):
            continue
        item = f"{h1_i:02d}:{m1} - {h2_i:02d}:{m2}"
        if item not in result:
            result.append(item)
    return result


def parse_json_if_possible(text: str, target_date: datetime) -> list[str] | None:
    stripped = text.lstrip()
    if not (stripped.startswith("{") or stripped.startswith("[")):
        return None
    try:
        data = json.loads(stripped)
    except Exception:
        return None

    d_dot = target_date.strftime("%d.%m.%Y")
    d_iso = target_date.strftime("%Y-%m-%d")

    def walk(node, matched_date=False, matched_queue=False):
        found = []
        if isinstance(node, dict):
            vals = " ".join(str(v) for v in node.values())
            m_date = matched_date or (d
