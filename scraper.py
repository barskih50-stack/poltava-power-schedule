import json
from datetime import datetime
import requests
from bs4 import BeautifulSoup

today = datetime.now().strftime("%d-%m-%Y")

url = "https://poe.pl.ua"
payload = {"seldate": f'{{"date_in":"{today}"}}'}
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "X-Requested-With": "XMLHttpRequest",
}

try:
  response = requests.post(url, data=payload, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")

  schedule_data = {"updated_at": datetime.now().isoformat(), "queues": {}}

  rows = soup.find_all("tr")
  for row in rows:
    cols = [c.text.strip() for c in row.find_all(["td", "th"])]
    if cols and len(cols) > 1:
      schedule_data["queues"][cols[0]] = cols[1:]

  with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(schedule_data, f, ensure_ascii=False, indent=2)

  print("Графік успішно оновлено!")
except Exception as e:
  print(f"Помилка: {e}")
