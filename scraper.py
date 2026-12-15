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

DASHBOARD_FILE = "dashboard.json"
BOT_SCHEDULE_FILE = "schedule.json"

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


def load_json_safe(path: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def main():
    kyiv_now = get_kyiv_now()
    today_str = kyiv_now.strftime("%d.%m.%Y")
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")
    updated_at = kyiv_now.strftime("%d.%m.%Y %H:%M")

    prev_bot = load_json_safe(BOT_SCHEDULE_FILE)
    prev_today = prev_bot.get("today") if isinstance(prev_bot.get("today"), dict) else {}
    prev_tomorrow = prev_bot.get("tomorrow") if isinstance(prev_bot.get("tomorrow"), dict) else {}

    today_block = {
        "queue": "5.1",
        "source_type": "today",
        "schedule_date": today_str,
        "updated_at": updated_at,
        "outages": [],
    }
    tomorrow_block = None
    status = "ok"

    try:
        # 1. Дані на сьогодні з основної сторінки
        cur_date, cur_outages = fetch_slots_and_date(
            domain + today_path, fallback_date=today_str
        )
        today_block["schedule_date"] = cur_date or today_str
        today_block["outages"] = cur_outages

        # Якщо основна сторінка ще показує дату попереднього дня, а в prev_tomorrow уже була дата на сьогодні — підхоплюємо її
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
            tomorrow_block = {
                "queue": "5.1",
                "source_type": "tomorrow",
                "schedule_date": tmr_date or tomorrow_str,
                "updated_at": updated_at,
                "outages": tmr_outages,
            }

    except Exception as e:
        status = f"error: {str(e)}"

    # Для дашборду: беремо tomorrow тільки коли його дата вже настала (00:00+ цього дня), інакше — today
    if tomorrow_block and tomorrow_block.get("schedule_date") == today_str:
        dashboard_payload = {
            **tomorrow_block,
            "status": status,
        }
    else:
        dashboard_payload = {
            **today_block,
            "status": status,
        }

    # Для Telegram-бота: пріоритет — свіжий графік на завтра одразу при появі
    bot_active = tomorrow_block if tomorrow_block else today_block
    bot_payload = {
        "queue": "5.1",
        "source_type": bot_active["source_type"],
        "schedule_date": bot_active["schedule_date"],
        "updated_at": updated_at,
        "outages": bot_active["outages"],
        "today": today_block,
        "tomorrow": tomorrow_block,
        "status": status,
    }

    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        json.dump(dashboard_payload, f, ensure_ascii=False, indent=2)

    with open(BOT_SCHEDULE_FILE, "w", encoding="utf-8") as f:
        json.dump(bot_payload, f, ensure_ascii=False, indent=2)

    print(
        f"Готово! Дашборд ({dashboard_payload['schedule_date']}): {len(dashboard_payload['outages'])} слотів | "
        f"Бот ({bot_payload['schedule_date']}, {bot_payload['source_type']}): {len(bot_payload['outages'])} слотів"
    )


if __name__ == "__main__":
    main()
