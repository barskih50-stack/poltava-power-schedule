import json
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup

url = "https://bezsvitla.com.ua/poltavska-oblast/cherha-5-1"
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

result = {
    "queue": "5.1",
    "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    "intervals": [],
    "status": "ok",
}

try:
  response = requests.get(url, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")
  page_text = soup.get_text(" ", strip=True)

  # Шукаємо всі часові проміжки формату 08:00–11:30 або 08:00-11:30
  times = re.findall(r"\b\d{2}:\d{2}\s*[–-]\s*\d{2}:\d{2}\b", page_text)
  # Залишаємо унікальні інтервали зі збереженням порядку
  result["intervals"] = list(dict.fromkeys(times))

except Exception as e:
  result["status"] = f"error: {str(e)}"

with open("schedule.json", "w", encoding="utf-8") as f:
  json.dump(result, f, ensure_ascii=False, indent=2)

print("Оновлення завершено!")
