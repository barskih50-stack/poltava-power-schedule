import json
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup

# Повне посилання на сторінку черги 5.1 у Полтавській області
domain = "https://bezsvitla.com.ua"
path = "/poltavska-oblast/cherha-5-1"
url = domain + path

headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

result = {
    "queue": "5.1",
    "updated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
    "raw_rows": [],
    "status": "ok",
}

try:
  response = requests.get(url, headers=headers, timeout=15)
  soup = BeautifulSoup(response.text, "html.parser")

  for text_node in soup.find_all(
      string=re.compile(r"\d{2}:\d{2}\s*[–-]\s*\d{2}:\d{2}")
  ):
    parent = text_node.parent
    grandparent = parent.parent if parent else None
    block = grandparent if grandparent else parent

    if block:
      classes = " ".join(block.get("class", []))
      text = block.get_text(" ", strip=True)
      entry = f"[{classes}] {text}"
      if entry not in result["raw_rows"] and len(entry) < 150:
        result["raw_rows"].append(entry)

except Exception as e:
  result["status"] = f"error: {str(e)}"

with open("schedule.json", "w", encoding="utf-8") as f:
  json.dump(result, f, ensure_ascii=False, indent=2)

print("Готово!")
