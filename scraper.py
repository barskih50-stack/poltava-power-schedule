import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

domain = "https://bezsvitla.com.ua"
today_path = "/poltavska-oblast/cherha-5-1"
tomorrow_path = "/poltavska-oblast/cherha-5-1/grafik-na-zavtra"

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get_kyiv_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=2)


def extract_schedule_date(soup: BeautifulSoup, fallback_date: str | None = None) -> str | None:
    candidates = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div", "span", "time"]):
        txt = tag.get_text(" ", strip=True)
        if not txt or len(txt) > 180:
            continue
        if any(
            word in txt.lower()
            for word in ("графік", "відключ", "черга", "сьогодні", "завтра", "на ")
        ):
            matches = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", txt)
            candidates.extend(matches)

    if candidates:
        return candidates[0]

    full_text = soup.get_text(" ", strip=True)
    all_dates = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", full_text)
    if all_dates:
        return all_dates[0]

    return fallback_date


def fetch_slots_and_date(url: str, fallback_date: str | None = None) -> tuple[str | None, list[str]]:
    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    sched_date = extract_schedule_date(soup, fallback_date=fallback_date)
    outages = []
    off_slots = soup.find_all(class_="bz-schedule-slot--off")
    for slot in off_slots:
        time_text = slot.get_text(" ", strip=True)
        if time_text and time_text not in outages:
            outages.append(time_text)

    return sched_date, outages


def load_existing_schedule(path: str = "schedule.json") -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def main():
    kyiv_now = get_kyiv_now()
    today_str = kyiv_now.strftime("%d.%m.%Y")
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")
    updated_at = kyiv_now.strftime("%d.%m.%Y %H:%M")

    prev = load_existing_schedule()
    prev_today = prev.get("today") if isinstance(prev.get("today"), dict) else {}
    prev_tomorrow = prev.get("tomorrow") if isinstance(prev.get("tomorrow"), dict) else {}

    today_block = {
        "schedule_date": today_str,
        "updated_at": updated_at,
        "outages": [],
    }
    tomorrow_block = {
        "schedule_date": None,
        "updated_at": updated_at,
        "outages": [],
    }
    has_tomorrow = False
    status = "ok"

    try:
        # 1. Дані на сьогодні з основної сторінки
        cur_date, cur_outages = fetch_slots_and_date(domain + today_path, fallback_date=today_str)
        today_block["schedule_date"] = cur_date or today_str
        today_block["outages"] = cur_outages

        # Якщо основна сторінка ще показує вчорашню дату, а в prev_tomorrow уже була дата на сьогодні — підхоплюємо її
        if (
            today_block["schedule_date"] != today_str
            and prev_tomorrow.get("schedule_date") == today_str
            and prev_tomorrow.get("outages")
        ):
            today_block["schedule_date"] = today_str
            today_block["outages"] = prev_tomorrow["outages"]
        elif not today_block["outages"] and prev_today.get("schedule_date") == today_str:
            today_block["outages"] = prev_today.get("outages", [])

        # 2. Дані на завтра зі сторінки /grafik-na-zavtra
        tmr_date, tmr_outages = fetch_slots_and_date(
            domain + tomorrow_path, fallback_date=tomorrow_str
        )
        if tmr_outages or tmr_date == tomorrow_str:
            has_tomorrow = True
            tomorrow_block["schedule_date"] = tmr_date or tomorrow_str
            tomorrow_block["outages"] = tmr_outages

    except Exception as e:
        status = f"error: {str(e)}"

    # Для Telegram-бота пріоритет — свіжий графік на завтра (якщо він є), інакше — сьогоднішній
    active_for_bot = tomorrow_block if has_tomorrow else today_block

    result = {
        "queue": "5.1",
        "source_type": "tomorrow" if has_tomorrow else "today",
        "schedule_date": active_for_bot["schedule_date"],
        "updated_at": updated_at,
        "outages": active_for_bot["outages"],
        "today": today_block,
        "tomorrow": tomorrow_block if has_tomorrow else None,
        "status": status,
    }

    with open("schedule.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(
        f"Готово! Сьогодні ({today_block['schedule_date']}): {len(today_block['outages'])} слотів | "
        f"Завтра ({tomorrow_block['schedule_date']}): {len(tomorrow_block['outages'])} слотів"
    )


if __name__ == "__main__":
    main()
