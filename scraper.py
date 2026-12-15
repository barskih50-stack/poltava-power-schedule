import json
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
    """
    Шукає дату у форматі ДД.ММ.РРРР у заголовках і тексті сторінки.
    Якщо на сторінці немає окремої дати — повертає fallback_date або None.
    """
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


def main():
    kyiv_now = get_kyiv_now()
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")

    result = {
        "queue": "5.1",
        "source_type": "today",
        "schedule_date": None,
        "updated_at": kyiv_now.strftime("%d.%m.%Y %H:%M"),
        "outages": [],
        "status": "ok",
    }

    try:
        # 1. Спочатку пробуємо сторінку графіка на завтра
        tmr_date, tmr_outages = fetch_slots_and_date(
            domain + tomorrow_path, fallback_date=tomorrow_str
        )
        if tmr_outages or tmr_date == tomorrow_str:
            result["source_type"] = "tomorrow"
            result["schedule_date"] = tmr_date or tomorrow_str
            result["outages"] = tmr_outages
        else:
            # 2. Якщо на завтра ще немає — беремо поточну сторінку черги 5.1
            cur_date, cur_outages = fetch_slots_and_date(domain + today_path)
            result["source_type"] = "today"
            result["schedule_date"] = cur_date
            result["outages"] = cur_outages

    except Exception as e:
        result["status"] = f"error: {str(e)}"

    with open("schedule.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(
        f"Готово! Джерело: {result['source_type']}, "
        f"Дата в графіку: {result['schedule_date']}, слотів: {len(result['outages'])}"
    )


if __name__ == "__main__":
    main()
