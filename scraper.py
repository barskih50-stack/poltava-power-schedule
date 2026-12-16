import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

DOMAIN = "https://bezsvitla.com.ua"
# Перевір на сайті актуальні шляхи для черги 5.1 (сьогодні та завтра)
TODAY_PATH = "/poltava-oblast/cherha-5-1"
TOMORROW_PATH = "/poltava-oblast/cherha-5-1/grafik-na-zavtra"

DASHBOARD_FILE = "dashboard.json"
SCHEDULE_FILE = "schedule.json"
BOT_TOMORROW_FILE = "tomorrow_bot.json"

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get_kyiv_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=2)


def normalize_date_str(raw: str | None) -> str | None:
    if not raw:
        return None
    m = re.search(r"\b(\d{2})[./](\d{2})[./](\d{4})\b", str(raw))
    if not m:
        return None
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"


def extract_schedule_date(soup: BeautifulSoup) -> str | None:
    candidates = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div", "span", "time"]):
        txt = tag.get_text(" ", strip=True)
        if not txt or len(txt) > 180:
            continue
        if any(
            word in txt.lower()
            for word in ("графік", "відключ", "черга", "сьогодні", "завтра", "на ")
        ):
            matches = re.findall(r"\b\d{2}[./]\d{2}[./]\d{4}\b", txt)
            for m in matches:
                norm = normalize_date_str(m)
                if norm:
                    candidates.append(norm)

    if candidates:
        return candidates[0]

    full_text = soup.get_text(" ", strip=True)
    all_dates = re.findall(r"\b\d{2}[./]\d{2}[./]\d{4}\b", full_text)
    for d in all_dates:
        norm = normalize_date_str(d)
        if norm:
            return norm

    return None


def fetch_slots_and_date(url: str) -> tuple[str | None, list[str]]:
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    sched_date = extract_schedule_date(soup)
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

    prev_schedule = load_json_safe(SCHEDULE_FILE)
    prev_today = prev_schedule.get("today") if isinstance(prev_schedule.get("today"), dict) else {}
    prev_bot_tmr = load_json_safe(BOT_TOMORROW_FILE)

    today_block = {
        "queue": "5.1",
        "source_type": "today",
        "schedule_date": today_str,
        "updated_at": updated_at,
        "outages": [],
    }
    tomorrow_block = None
    errors = []

    # 1. Графік виключно на поточний день (today_str)
    try:
        cur_date, cur_outages = fetch_slots_and_date(DOMAIN + TODAY_PATH)
        print(f"DEBUG сьогодні: date={cur_date}, slots={cur_outages}, expected={today_str}")

        if cur_date == today_str:
            today_block["schedule_date"] = today_str
            today_block["outages"] = cur_outages
        elif (
            prev_bot_tmr.get("schedule_date") == today_str
            and prev_bot_tmr.get("outages")
        ):
            today_block["schedule_date"] = today_str
            today_block["outages"] = prev_bot_tmr["outages"]
        elif (
            prev_today.get("schedule_date") == today_str
            and prev_today.get("outages")
        ):
            today_block["schedule_date"] = today_str
            today_block["outages"] = prev_today["outages"]
    except Exception as e:
        err_msg = f"today: {str(e)}"
        errors.append(err_msg)
        print(f"DEBUG помилка сьогодні: {err_msg}")
        if prev_today.get("schedule_date") == today_str and prev_today.get("outages"):
            today_block["outages"] = prev_today["outages"]

    # 2. Графік на наступний день для Telegram-бота
    try:
        tmr_date, tmr_outages = fetch_slots_and_date(DOMAIN + TOMORROW_PATH)
        print(f"DEBUG завтра: date={tmr_date}, slots={tmr_outages}, expected={tomorrow_str}")

        if tmr_outages and tmr_date in (None, tomorrow_str):
            tomorrow_block = {
                "queue": "5.1",
                "source_type": "tomorrow",
                "schedule_date": tomorrow_str,
                "updated_at": updated_at,
                "outages": tmr_outages,
            }
    except Exception as e:
        err_msg = f"tomorrow: {str(e)}"
        errors.append(err_msg)
        print(f"DEBUG помилка завтра: {err_msg}")

    status = "ok" if not errors else f"error: {'; '.join(errors)}"

    # Дашборд завжди отримує ТІЛЬКИ поточний день (today_block)
    schedule_payload = {
        "queue": "5.1",
        "source_type": "today",
        "schedule_date": today_block["schedule_date"],
        "updated_at": today_block["updated_at"],
        "outages": today_block["outages"],
        "today": today_block,
        "tomorrow": tomorrow_block,
        "status": status,
    }

    dashboard_payload = {
        "queue": "5.1",
        "source_type": "today",
        "schedule_date": today_block["schedule_date"],
        "updated_at": today_block["updated_at"],
        "outages": today_block["outages"],
        "status": status,
    }

    with open(SCHEDULE_FILE, "w", encoding="utf-8") as f:
        json.dump(schedule_payload, f, ensure_ascii=False, indent=2)

    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        json.dump(dashboard_payload, f, ensure_ascii=False, indent=2)

    if tomorrow_block:
        bot_tomorrow_payload = {
            **tomorrow_block,
            "status": status,
        }
        with open(BOT_TOMORROW_FILE, "w", encoding="utf-8") as f:
            json.dump(bot_tomorrow_payload, f, ensure_ascii=False, indent=2)
    elif os.path.exists(BOT_TOMORROW_FILE):
        try:
            os.remove(BOT_TOMORROW_FILE)
        except OSError:
            pass

    print(
        f"Готово! Сьогодні ({today_block['schedule_date']}): {len(today_block['outages'])} слотів | "
        f"Завтра для бота: {tomorrow_block['schedule_date'] if tomorrow_block else 'немає'}"
    )


if __name__ == "__main__":
    main()
