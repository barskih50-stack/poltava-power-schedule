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
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.3
