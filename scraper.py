import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

domain = "https://bezsvitla.com.ua"
path = "/poltavska-oblast/cherha-5-1"
url = domain + path

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get_kyiv_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=2)


def extract_schedule_date(soup: BeautifulSoup) -> str | None:
    """
    Шукає дату у форматі ДД.ММ.РРРР у заголовках і тексті сторінки.
    Якщо на сторінці немає окремої дати дня — повертає None.
    """
    candidates = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "div", "span", "time"]):
        txt = tag.get_text(" ", strip=True)
        if not txt or len(txt) > 180:
            continue
        if any(word in txt.lower() for word in ("графік", "відключ", "черга", "сьогодні", "завтра", "на ")):
            matches = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", txt)
            for m in matches:
                candidates.append(m)

    if candidates:
        return candidates[0]

    full_text = soup.get_text(" ", strip=True)
    all_dates = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", full_text)
    return all_dates[0] if all_dates else None


def main():
    kyiv_time = get_kyiv_now()

    result = {
        "queue": "5.1",
        "schedule_date": None,
        "updated_at": kyiv_time.strftime("%d.%m.%Y %H:%M"),
        "outages": [],
        "status": "ok",
    }

    try:
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        result["schedule_date"] = extract_schedule_date(soup)

        # Знаходимо всі слоти саме з класом відключення (bz-schedule-slot--off)
        off_slots = soup.find_all(class_="bz-schedule-slot--off")
        for slot in off_slots:
            time_text = slot.get_text(" ", strip=True)
            if time_text and time_text not in result["outages"]:
                result["outages"].append(time_text)

    except Exception as e:
        result["status"] = f"error: {str(e)}"

    with open("schedule.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"Готово! Дата в графіку: {result['schedule_date']}, слотів: {len(result['outages'])}")


if __name__ == "__main__":
    main()
