import json
from datetime import datetime, timedelta
import requests
from bs4 import BeautifulSoup

domain = "https://bezsvitla.com.ua"
path = "/poltavska-oblast/cherha-5-1"
url = domain + path

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Додаємо +2 години до серверного часу UTC, щоб був київський час
kyiv_time = datetime.utcnow() + timedelta(hours=2)

result = {
    "queue": "5.1",
    "updated_at": kyiv_time.strftime("%d.%m.%Y %H:%M"),
    "outages": [],
    "status": "ok",
}

try:
  response = requests.get(url, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")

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

print("Готово!")
