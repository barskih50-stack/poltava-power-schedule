import json
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup

url = "https://bezsvitla.com.ua"
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

result = {
    "queue": "5.1",
    "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    "outages": [],
    "status": "ok",
}

try:
  response = requests.get(url, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")

  # Шукаємо рядки таблиці або блоки розкладу
  for row in soup.find_all(["tr", "div", "li"]):
    text = row.get_text(" ", strip=True)
    # Перевіряємо, чи є в рядку час формату 00:00 - 00:00
    time_match = re.search(r"\b(\d{2}:\d{2}\s*[–-]\s*\d{2}:\d{2})\b", text)
    if time_match and len(text) < 100:
      interval = time_match.group(1)
      # Перевіряємо ознаки відключення (текст або CSS-класи червоного/сірого кольору)
      row_html = str(row).lower()
      is_off = any(
          word in text.lower()
          for word in ["немає", "відключення", "вимкнено", "гарантоване"]
      ) or any(
          cls in row_html
          for cls in ["off", "outage", "red", "danger", "blackout", "inactive"]
      )
      if is_off and interval not in result["outages"]:
        result["outages"].append(interval)

except Exception as e:
  result["status"] = f"error: {str(e)}"

with open("schedule.json", "w", encoding="utf-8") as f:
  json.dump(result, f, ensure_ascii=False, indent=2)

print("Оновлення завершено!")
