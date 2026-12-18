import hashlib
import json
import os
import re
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

TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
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
    """Нормалізує й об'єднує інтервали HH:MM-HH:MM БЕЗ округлення хвилин."""
    parsed: list[tuple[int, int]] = []
    for item in raw_intervals:
        text = str(item).strip()
        m = INTERVAL_RE.search(text)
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
    """Будує 48 півгодинних слотів (00:00-00:30 ... 23:30-24:00)."""
    intervals: list[tuple[int, int]] = []
    for item in outages:
        m = INTERVAL_RE.search(str(item))
        if not m:
            continue
        s = hm_to_minutes(m.group(1), is_end=False)
        e = hm_to_minutes(m.group(2), is_end=True)
        if s is not None and e is not None and e > s:
            intervals.append((s, e))

    slots: list[dict] = []
    for idx in range(48):
        slot_start = idx * 30
        slot_end = (idx + 1) * 30
        is_off = any(s < slot_end and e > slot_start for s, e in intervals)
        slots.append(
            {
                "index": idx,
                "start": minutes_to_hm(slot_start),
                "end": minutes_to_hm(slot_end, is_end=True),
                "status": "off" if is_off else "on",
            }
        )
    return slots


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
    text = unescape(no_tags)
    return re.sub(r"[ \t\r\f\v]+", " ", text)


def fetch_url(url: str, timeout: int = 20) -> str | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; PoltavaScheduleBot/1.0)",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        return raw.decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, Exception) as exc:
        print(f"Fetch failed for {url}: {exc}")
        return None


def extract_queue_intervals_from_text(text: str, queue: str) -> list[str]:
    """Шукає інтервали саме для потрібної черги (наприклад 5.1) у тексті/JSON."""
    queue_esc = re.escape(queue)
    candidates: list[str] = []

    # 1. Рядки або фрагменти з явною згадкою черги
    for line in re.split(r"[\r\n]+", text):
        if re.search(rf"(?:черга|queue|черг[аи])\s*[:№-]?\s*{queue_esc}(?!\d)", line, re.I):
            for m in INTERVAL_RE.finditer(line):
                candidates.append(f"{m.group(1)}-{m.group(2)}")

    # 2. Якщо це JSON-подібний текст із ключем черги
    if not candidates and queue_esc in text:
        for block in re.finditer(rf'"{queue_esc}"\s*:\s*\[([^\]]+)\]', text):
            for m in INTERVAL_RE.finditer(block.group(1)):
                candidates.append(f"{m.group(1)}-{m.group(2)}")

    return normalize_intervals(candidates)


def extract_dates_from_text(text: str) -> list[str]:
    seen: list[str] = []
    for m in DATE_RE.finditer(text):
        d = m.group(1)
        if d not in seen:
            seen.append(d)
    return seen


def load_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_day_payload(
    queue: str,
    schedule_date: str,
    outages: list[str],
    status: str,
    source: str,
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

        # Спроба розпарсити як структурований JSON
        parsed_json = None
        try:
            parsed_json = json.loads(raw)
        except Exception:
            parsed_json = None

        if isinstance(parsed_json, dict):
            for key in ("today", "tomorrow"):
                entry = parsed_json.get(key)
                if isinstance(entry, dict):
                    q = str(entry.get("queue", queue))
                    if q == queue:
                        d = str(entry.get("schedule_date") or (today_str if key == "today" else tomorrow_str))
                        ivs = normalize_intervals(entry.get("outages", []))
                        if ivs:
                            parsed_by_date[d] = (ivs, url)

        plain = strip_html_to_text(raw)
        ivs = extract_queue_intervals_from_text(plain, queue) or extract_queue_intervals_from_text(raw, queue)
        if ivs:
            dates = extract_dates_from_text(plain)
            if tomorrow_str in dates and tomorrow_str not in parsed_by_date:
                parsed_by_date[tomorrow_str] = (ivs, url)
            elif today_str in dates and today_str not in parsed_by_date:
                parsed_by_date[today_str] = (ivs, url)
            elif not fallback_intervals:
                fallback_intervals = ivs
                fallback_source = url

    # Формуємо TODAY
    if today_str in parsed_by_date:
        ivs, src = parsed_by_date[today_str]
        today_payload = build_day_payload(queue, today_str, ivs, "live", src)
    elif fallback_intervals:
        today_payload = build_day_payload(queue, today_str, fallback_intervals, "live_unverified_date", fallback_source)
    else:
        cached_today = prev_cache.get("today") or prev_schedule.get("today") or {}
        cached_outages = normalize_intervals(cached_today.get("outages", [])) if isinstance(cached_today, dict) else []
        cached_date = cached_today.get("schedule_date") or today_str if isinstance(cached_today, dict) else today_str
        status = "stale_fallback" if cached_outages else "pending"
        today_payload = build_day_payload(queue, cached_date, cached_outages, status, "cache")

    # Формуємо TOMORROW
    if tomorrow_str in parsed_by_date:
        ivs, src = parsed_by_date[tomorrow_str]
        tomorrow_payload = build_day_payload(queue, tomorrow_str, ivs, "live", src)
    else:
        cached_tomorrow = prev_cache.get("tomorrow") or prev_schedule.get("tomorrow") or {}
        if isinstance(cached_tomorrow, dict) and cached_tomorrow.get("schedule_date") == tomorrow_str:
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
            "tomorrow": tomorrow_payload if tomorrow_payload["outages"] else prev_cache.get("tomorrow", {}),
        }
        CACHE_PATH.write_text(
            json.dumps(cache_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    print(
        f"today={today_payload['status']} ({len(today_payload['outages'])} slots, "
        f"src={today_payload['source']}) | "
        f"tomorrow={tomorrow_payload['status']} ({len(tomorrow_payload['outages'])} slots, "
        f"src={tomorrow_payload['source']})"
    )
    return result


def run_self_test() -> None:
    samples = [
        "Черга 5.1: 10:00-13:30, 16:00-19:30, 22:00-24:00",
        "5.1 — 19:30–22:00",
    ]
    extracted = []
    for s in samples:
        extracted.extend(extract_queue_intervals_from_text(s, "5.1"))
    normalized = normalize_intervals(extracted)
    slots_19_30 = [
        sl for sl in build_48_slots(normalized) if sl["start"] in ("19:00", "19:30", "20:00")
    ]
    print("Normalized:", normalized)
    print("Minutes:", compute_outage_minutes(normalized))
    print("Slots around 19:30:", slots_19_30)


if __name__ == "__main__":
    import sys

    if "--test-parse" in sys.argv:
        run_self_test()
    else:
        scrape_all()
