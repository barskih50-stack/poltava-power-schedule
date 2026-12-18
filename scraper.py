import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Kyiv")
ROOT = Path(__file__).resolve().parent

SCHEDULE_PATH = ROOT / "schedule.json"
DASHBOARD_PATH = ROOT / "dashboard.json"
CACHE_PATH = ROOT / "scraper_cache.json"

DEFAULT_QUEUE = os.environ.get("QUEUE", "5.1").strip() or "5.1"
EXTRA_URLS = [
    u.strip()
    for u in os.environ.get("EXTRA_SCHEDULE_URLS", "").split(",")
    if u.strip()
]

INTERVAL_RE = re.compile(
    r"(?<!\d)"
    r"((?:[01]?\d|2[0-3]):[0-5]\d)"
    r"\s*[-–—−~до]+\s*"
    r"((?:[01]?\d|2[0-3]):[0-5]\d|24:00)"
    r"(?!\d)"
)
DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")


def hm_to_minutes(value: str, is_end: bool = False) -> int | None:
    s = value.strip()
    if s == "24:00":
        return 1440
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", s)
    if not m:
        return None
    total = int(m.group(1)) * 60 + int(m.group(2))
    if is_end and total == 0:
        return 1440
    return total


def minutes_to_hm(minutes: int, is_end: bool = False) -> str:
    if is_end and minutes >= 1440:
        return "24:00"
    minutes = max(0, min(1440, minutes))
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}"


def normalize_intervals(raw_intervals: list[str]) -> list[str]:
    parsed: list[tuple[int, int]] = []
    for item in raw_intervals:
        m = INTERVAL_RE.search(str(item).strip())
        if not m:
            continue
        start_m = hm_to_minutes(m.group(1), is_end=False)
        end_m = hm_to_minutes(m.group(2), is_end=True)
        if start_m is None or end_m is None or end_m <= start_m:
            continue
        parsed.append((start_m, end_m))

    if not parsed:
        return []

    parsed.sort()
    merged: list[list[int]] = [[parsed[0][0], parsed[0][1]]]
    for start_m, end_m in parsed[1:]:
        last = merged[-1]
        if start_m <= last[1]:
            last[1] = max(last[1], end_m)
        else:
            merged.append([start_m, end_m])

    return [f"{minutes_to_hm(s)}-{minutes_to_hm(e, is_end=True)}" for s, e in merged]


def build_48_slots(outages: list[str]) -> list[dict]:
    intervals: list[tuple[int, int]] = []
    for item in outages:
        m = INTERVAL_RE.search(str(item))
        if not m:
            continue
        s = hm_to_minutes(m.group(1), is_end=False)
        e = hm_to_minutes(m.group(2), is_end=True)
        if s is not None and e is not None and e > s:
            intervals.append((s, e))

    return [
        {
            "index": idx,
            "start": minutes_to_hm(idx * 30),
            "end": minutes_to_hm((idx + 1) * 30, is_end=True),
            "status": "off"
            if any(s < (idx + 1) * 30 and e > idx * 30 for s, e in intervals)
            else "on",
        }
        for idx in range(48)
    ]


def compute_outage_minutes(outages: list[str]) -> int:
    total = 0
    for item in normalize_intervals(outages):
        m = INTERVAL_RE.search(item)
        if not m:
            continue
        s = hm_to_minutes(m.group(1), is_end=False)
        e = hm_to_minutes(m.group(2), is_end=True)
        if s is not None and e is not None and e > s:
            total += e - s
    return total


def strip_html_to_text(raw: str) -> str:
    no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    return re.sub(r"[ \t\r\f\v]+", " ", unescape(no_tags))


def fetch_url(url: str, timeout: int = 15, retries: int = 3) -> str | None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
        "Cache-Control": "no-cache",
        "Connection": "close",
    }
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, Exception):
            if attempt < retries:
                time.sleep(1.5 * attempt)
                continue
            return None


def extract_queue_intervals_from_text(text: str, queue: str) -> list[str]:
    queue_esc = re.escape(queue)
    candidates: list[str] = []

    for line in re.split(r"[\r\n]+", text):
        if re.search(rf"(?:черга|queue|черг[аи])\s*[:№-]?\s*{queue_esc}(?!\d)", line, re.I):
            for m in INTERVAL_RE.finditer(line):
                candidates.append(f"{m.group(1)}-{m.group(2)}")

    if not candidates and queue_esc in text:
        for block in re.finditer(rf'"{queue_esc}"\s*:\s*\[([^\]]+)\]', text):
            for m in INTERVAL_RE.finditer(block.group(1)):
                candidates.append(f"{m.group(1)}-{m.group(2)}")

    return normalize_intervals(candidates)


def extract_dates_from_text(text: str) -> list[str]:
    seen: list[str] = []
    for m in DATE_RE.finditer(text):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def parse_outage_data_ua_json(
    data: dict, queue: str, today_str: str, tomorrow_str: str
) -> dict[str, tuple[list[str], str]]:
    """Парсить poltava.json (fact.data -> ts -> GPVx.y), ігноруючи maybe/mfirst/msecond."""
    result: dict[str, tuple[list[str], str]] = {}
    if not isinstance(data, dict):
        return result

    fact = data.get("fact")
    if not isinstance(fact, dict):
        return result

    fact_data = fact.get("data")
    if not isinstance(fact_data, dict):
        return result

    gpv_key = f"GPV{queue}"

    for ts_key, queues_map in fact_data.items():
        if not isinstance(queues_map, dict):
            continue
        hours_map = queues_map.get(gpv_key)
        if not isinstance(hours_map, dict):
            continue

        try:
            dt = datetime.fromtimestamp(int(ts_key), tz=TZ)
            date_str = dt.strftime("%d.%m.%Y")
        except Exception:
            continue

        if date_str not in (today_str, tomorrow_str):
            continue

        confirmed_raw: list[str] = []
        for h in range(1, 25):
            status = str(hours_map.get(str(h), "")).strip().lower()
            start_h = h - 1
            if status == "no":
                confirmed_raw.append(f"{start_h:02d}:00-{h:02d}:00")
            elif status == "first":
                confirmed_raw.append(f"{start_h:02d}:00-{start_h:02d}:30")
            elif status == "second":
                confirmed_raw.append(f"{start_h:02d}:30-{h:02d}:00")

        norm = normalize_intervals(confirmed_raw)
        if norm:
            result[date_str] = (norm, "outage-data-ua")

    return result


def load_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_day_payload(
    queue: str, schedule_date: str, outages: list[str], status: str, source: str
) -> dict:
    normalized = normalize_intervals(outages)
    total_minutes = compute_outage_minutes(normalized)
    return {
        "queue": queue,
        "schedule_date": schedule_date,
        "status": status,
        "source": source,
        "outages": normalized,
        "outage_minutes": total_minutes,
        "outage_hours": round(total_minutes / 60, 2),
        "slots": build_48_slots(normalized),
        "updated_at": datetime.now(TZ).isoformat(timespec="seconds"),
    }


def scrape_all(queue: str = DEFAULT_QUEUE, urls: list[str] | None = None) -> dict:
    target_urls = urls if urls is not None else EXTRA_URLS
    now_kyiv = datetime.now(TZ)
    today_str = now_kyiv.strftime("%d.%m.%Y")
    tomorrow_str = (now_kyiv + timedelta(days=1)).strftime("%d.%m.%Y")

    prev_cache = load_json_safe(CACHE_PATH)
    prev_schedule = load_json_safe(SCHEDULE_PATH)

    parsed_by_date: dict[str, tuple[list[str], str]] = {}
    fallback_intervals: list[str] = []
    fallback_source = "none"

    for url in target_urls:
        raw = fetch_url(url)
        if not raw:
            continue

        parsed_json = None
        try:
            parsed_json = json.loads(raw)
        except Exception:
            parsed_json = None

        if isinstance(parsed_json, dict):
            ua_parsed = parse_outage_data_ua_json(
                parsed_json, queue, today_str, tomorrow_str
            )
            for d, (ivs, _src) in ua_parsed.items():
                parsed_by_date[d] = (ivs, url)

            for key in ("today", "tomorrow"):
                entry = parsed_json.get(key)
                if isinstance(entry, dict):
                    q = str(entry.get("queue", queue))
                    if q == queue:
                        d = str(
                            entry.get("schedule_date")
                            or (today_str if key == "today" else tomorrow_str)
                        )
                        ivs = normalize_intervals(entry.get("outages", []))
                        if ivs and d not in parsed_by_date:
                            parsed_by_date[d] = (ivs, url)

        plain = strip_html_to_text(raw)
        ivs = extract_queue_intervals_from_text(plain, queue) or extract_queue_intervals_from_text(
            raw, queue
        )
        if ivs:
            dates = extract_dates_from_text(plain)
            if tomorrow_str in dates and tomorrow_str not in parsed_by_date:
                parsed_by_date[tomorrow_str] = (ivs, url)
            elif today_str in dates and today_str not in parsed_by_date:
                parsed_by_date[today_str] = (ivs, url)
            elif not fallback_intervals:
                fallback_intervals = ivs
                fallback_source = url

    if today_str in parsed_by_date:
        ivs, src = parsed_by_date[today_str]
        today_payload = build_day_payload(queue, today_str, ivs, "live", src)
    elif fallback_intervals:
        today_payload = build_day_payload(
            queue, today_str, fallback_intervals, "live_unverified_date", fallback_source
        )
    else:
        cached_today = prev_cache.get("today") or prev_schedule.get("today") or {}
        cached_outages = (
            normalize_intervals(cached_today.get("outages", []))
            if isinstance(cached_today, dict)
            else []
        )
        cached_date = (
            cached_today.get("schedule_date") or today_str
            if isinstance(cached_today, dict)
            else today_str
        )
        status = "stale_fallback" if cached_outages else "pending"
        today_payload = build_day_payload(queue, cached_date, cached_outages, status, "cache")

    if tomorrow_str in parsed_by_date:
        ivs, src = parsed_by_date[tomorrow_str]
        tomorrow_payload = build_day_payload(queue, tomorrow_str, ivs, "live", src)
    else:
        cached_tomorrow = prev_cache.get("tomorrow") or prev_schedule.get("tomorrow") or {}
        if (
            isinstance(cached_tomorrow, dict)
            and cached_tomorrow.get("schedule_date") == tomorrow_str
        ):
            ivs = normalize_intervals(cached_tomorrow.get("outages", []))
            tomorrow_payload = build_day_payload(queue, tomorrow_str, ivs, "cache", "cache")
        else:
            tomorrow_payload = build_day_payload(queue, tomorrow_str, [], "pending", "none")

    result = {
        "queue": queue,
        "generated_at": now_kyiv.isoformat(timespec="seconds"),
        "today": today_payload,
        "tomorrow": tomorrow_payload,
    }

    SCHEDULE_PATH.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    DASHBOARD_PATH.write_text(
        json.dumps(today_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if today_payload["outages"] or tomorrow_payload["outages"]:
        cache_data = {
            "today": today_payload if today_payload["outages"] else prev_cache.get("today", {}),
            "tomorrow": tomorrow_payload
            if tomorrow_payload["outages"]
            else prev_cache.get("tomorrow", {}),
        }
        CACHE_PATH.write_text(
            json.dumps(cache_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    return result


if __name__ == "__main__":
    scrape_all()
