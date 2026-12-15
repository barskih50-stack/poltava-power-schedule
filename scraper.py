import json
from datetime import datetime
import requests

# Беремо вже зібрані дані з українського сервера моніторингу
source_url = "https://githubusercontent.com"

try:
  response = requests.get(source_url, timeout=15)
  data = response.json()
  data["local_updated_at"] = datetime.now().strftime("%d.%m.%Y %H:%M")

  with open("schedule.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

  print("Графік успішно скопійовано!")
except Exception as e:
  print(f"Помилка: {e}")
