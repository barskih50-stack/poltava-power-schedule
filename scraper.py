import json
from datetime import datetime
import requests

# Пряме посилання на відкритий парсер графіків Полтаваобленерго
source_url = "https://githubusercontent.com"

result = {
    "queue": "5.1",
    "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    "schedule": None,
    "status": "ok",
}

try:
  response = requests.get(source_url, timeout=15)
  full_data = response.json()

  # Шукаємо дані саме для черги 5.1 (формат може бути '5.1' або 'GPV5.1')
  raw_str = json.dumps(full_data)
  if "5.1" in raw_str:
    result["raw_data"] = full_data
  else:
    result["status"] = "Чергу 5.1 не знайдено у відповіді"

except Exception as e:
  result["status"] = f"error: {str(e)}"

with open("schedule.json", "w", encoding="utf-8") as f:
  json.dump(result, f, ensure_ascii=False, indent=2)

print("Оновлення завершено!")
