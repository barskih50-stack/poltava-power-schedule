import json
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup

url = "https://t.me"
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

schedule_data = {
    "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    "status": "ok",
    "latest_posts": [],
}

try:
  response = requests.get(url, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")

  # Знаходимо всі текстові повідомлення у каналі
  messages = soup.find_all("div", class_="tgme_widget_message_text")

  # Беремо останні 5 постів (від найсвіжішого до старішого)
  for msg in reversed(messages[-5:]):
    text = msg.get_text(separator="\n").strip()
    schedule_data["latest_posts"].append(text)

except Exception as e:
  schedule_data["status"] = f"error: {str(e)}"

# Гарантовано зберігаємо файл у будь-якому випадку
with open("schedule.json", "w", encoding="utf-8") as f:
  json.dump(schedule_data, f, ensure_ascii=False, indent=2)

print("Дані успішно збережено!")
