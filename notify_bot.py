import hashlib
import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEDULE_PATH = ROOT / "schedule.json"
DASHBOARD_PATH = ROOT / "dashboard.json"
TODAY_HASH_PATH = ROOT / "last_today_hash.txt"
TOMORROW_HASH_PATH = ROOT / "last_tomorrow_hash.txt"


def calc_hash(payload: dict) -> str:
    core = {
        "queue": payload.get("queue"),
        "schedule_date": payload.get("schedule_date"),
        "outages": payload.get("outages", []),
    }
    raw = json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def read_hash(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def write_hash(path: Path, value: str) -> None:
    path.write_text(value + "\n", encoding="utf-8")


def send_telegram(text: str) -> None:
    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("TG_BOT_TOKEN or TG_CHAT_ID is missing; skipping Telegram send.")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def format_message(title: str, data: dict) -> str:
    lines = [f"{title} (черга {data.get('queue')}, {data.get('schedule_date')}):"]
    for slot in data.get("outages", []):
        lines.append(f"• {slot}")
    src = data.get("source")
    if src and src != "none":
        lines.append(f"Джерело: {src}")
    return "\n".join(lines)


def main() -> None:
    if SCHEDULE_PATH.exists():
        schedule = json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
        today_data = schedule.get("today") or {}
        tomorrow_data = schedule.get("tomorrow") or {}
    elif DASHBOARD_PATH.exists():
        today_data = json.loads(DASHBOARD_PATH.read_text(encoding="utf-8"))
        tomorrow_data = {}
    else:
        print("No schedule file found.")
        return

    # 1. Перевірка змін на СЬОГОДНІ (не шлемо, якщо порожньо або хеш не змінився)
    today_outages = today_data.get("outages") or []
    if today_outages:
        today_hash = calc_hash(today_data)
        prev_today_hash = read_hash(TODAY_HASH_PATH)
        if today_hash != prev_today_hash:
            send_telegram(format_message("⚡ Зміни в графіку", today_data))
            write_hash(TODAY_HASH_PATH, today_hash)
            print("Sent Telegram update for TODAY.")
        else:
            print("TODAY unchanged; no Telegram message.")
    else:
        print("TODAY has no outages; skipping notification.")

    # 2. Перевірка графіка на ЗАВТРА (шлемо лише коли з'явився або змінився)
    tomorrow_outages = tomorrow_data.get("outages") or []
    if tomorrow_outages:
        tomorrow_hash = calc_hash(tomorrow_data)
        prev_tomorrow_hash = read_hash(TOMORROW_HASH_PATH)
        if tomorrow_hash != prev_tomorrow_hash:
            send_telegram(format_message("📅 Графік на завтра", tomorrow_data))
            write_hash(TOMORROW_HASH_PATH, tomorrow_hash)
            print("Sent Telegram update for TOMORROW.")
        else:
            print("TOMORROW unchanged; no Telegram message.")
    else:
        print("TOMORROW not published yet; skipping notification.")


if __name__ == "__main__":
    main()
