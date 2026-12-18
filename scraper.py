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
        "name": "extra_urls",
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
            "User-Agent": "PoltavaScheduleBot/1.0",
            "Accept": "text/html,application/xhtml+xml,application/json,*/*;q=0.8",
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
            m_date = matched_date or (d_dot in vals) or (d_iso in vals)
            m_queue = matched_queue or (QUEUE in vals)
            for k, v in node.items():
                if (
                    k in ("outages", "intervals", "slots", "hours")
                    and isinstance(v, list)
                    and (m_date or m_queue)
                ):
                    for item in v:
                        found.extend(normalize_intervals(str(item)))
                else:
                    found.extend(walk(v, m_date, m_queue))
        elif isinstance(node, list):
            for item in node:
                found.extend(walk(item, matched_date, matched_queue))
        return found

    intervals = walk(data)
    dedup = []
    for x in intervals:
        if x not in dedup:
            dedup.append(x)
    return dedup[:8] if dedup else None


def extract_intervals_for_day(text: str, target_date: datetime, queue: str) -> list[str]:
    json_res = parse_json_if_possible(text, target_date)
    if json_res:
        return json_res

    d_dot = target_date.strftime("%d.%m.%Y")
    d_iso = target_date.strftime("%Y-%m-%d")
    d_short = target_date.strftime("%d.%m")
    q_variants = {queue, queue.replace(".", ","), queue.replace(".", "-")}

    lines = text.splitlines()
    windows = []
    for i, line in enumerate(lines):
        has_q = any(q in line for q in q_variants)
        has_d = (d_dot in line) or (d_iso in line) or (d_short in line)
        if has_q or has_d:
            block = "\n".join(lines[max(0, i - 2) : min(len(lines), i + 10)])
            if any(q in block for q in q_variants):
                windows.append(block)

    outages = []
    for block in windows:
        for line in block.splitlines():
            low = line.lower()
            if any(skip in low for skip in ("світло буде", "є світло", "включення", "відновлення")):
                continue
            for interval in normalize_intervals(line):
                if interval not in outages:
                    outages.append(interval)

    if len(outages) > 8:
        return []
    return outages


def collect_day(target_date: datetime, source_type: str, prev_day: dict | None) -> dict:
    now_str = datetime.now(TZ).strftime("%d.%m.%Y %H:%M")
    d_dot = target_date.strftime("%d.%m.%Y")
    d_iso = target_date.strftime("%Y-%m-%d")

    for src in sorted(SOURCES, key=lambda s: s["priority"]):
        for tpl in src["urls"]:
            url = tpl.format(iso_date=d_iso, dot_date=d_dot)
            try:
                text = fetch_url(url)
                outages = extract_intervals_for_day(text, target_date, QUEUE)
                if outages:
                    return {
                        "queue": QUEUE,
                        "source_type": source_type,
                        "schedule_date": d_dot,
                        "updated_at": now_str,
                        "outages": outages,
                        "status": "ok",
                        "source": src["name"],
                        "source_url": url,
                    }
            except (urllib.error.URLError, TimeoutError, Exception) as exc:
                print(f"[{source_type}] {src['name']} failed ({url}): {exc}")

    if (
        source_type == "today"
        and prev_day
        and prev_day.get("schedule_date") == d_dot
        and prev_day.get("outages")
    ):
        return {
            "queue": QUEUE,
            "source_type": "today",
            "schedule_date": d_dot,
            "updated_at": now_str,
            "outages": prev_day["outages"],
            "status": "stale_fallback",
            "source": prev_day.get("source", "cache"),
        }

    return {
        "queue": QUEUE,
        "source_type": source_type,
        "schedule_date": d_dot,
        "updated_at": now_str,
        "outages": [],
        "status": "pending" if source_type == "tomorrow" else "not_found",
        "source": "none",
    }


def main() -> None:
    now = datetime.now(TZ)
    today_dt = now
    tomorrow_dt = now + timedelta(days=1)

    prev_dashboard = {}
    if DASHBOARD_PATH.exists():
        try:
            prev_dashboard = json.loads(DASHBOARD_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev_dashboard = {}

    prev_schedule = {}
    if SCHEDULE_PATH.exists():
        try:
            prev_schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev_schedule = {}

    prev_today = (
        prev_schedule.get("today")
        if isinstance(prev_schedule.get("today"), dict)
        else prev_dashboard
    )
    prev_tomorrow = (
        prev_schedule.get("tomorrow")
        if isinstance(prev_schedule.get("tomorrow"), dict)
        else None
    )

    today_data = collect_day(today_dt, "today", prev_today)
    tomorrow_data = collect_day(tomorrow_dt, "tomorrow", prev_tomorrow)

    if (
        not tomorrow_data["outages"]
        and prev_tomorrow
        and prev_tomorrow.get("schedule_date") == tomorrow_data["schedule_date"]
        and prev_tomorrow.get("outages")
    ):
        tomorrow_data = prev_tomorrow

    dashboard_payload = {
        "queue": today_data["queue"],
        "source_type": today_data["source_type"],
        "schedule_date": today_data["schedule_date"],
        "updated_at": today_data["updated_at"],
        "outages": today_data["outages"],
        "status": "ok" if today_data["outages"] else today_data["status"],
    }
    DASHBOARD_PATH.write_text(
        json.dumps(dashboard_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    schedule_payload = {
        "queue": QUEUE,
        "updated_at": now.strftime("%d.%m.%Y %H:%M"),
        "today": today_data,
        "tomorrow": tomorrow_data,
    }
    SCHEDULE_PATH.write_text(
        json.dumps(schedule_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(
        f"today={today_data['status']} ({len(today_data['outages'])} slots, src={today_data.get('source')}) | "
        f"tomorrow={tomorrow_data['status']} ({len(tomorrow_data['outages'])} slots, src={tomorrow_data.get('source')})"
    )


if __name__ == "__main__":
    main()
