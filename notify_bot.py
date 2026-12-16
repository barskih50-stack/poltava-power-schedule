import hashlib
import io
import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_ID = os.environ.get("CHAT_ID") or os.environ.get("ADMIN_ID") or "203088487"
LAST_TOMORROW_STATE_FILE = "last_tomorrow_hash.txt"
TOMORROW_BOT_FILE = "tomorrow_bot.json"


def get_kyiv_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=2)


def outages_to_half_hours(outages_list: list[str]) -> tuple[list[int], str]:
    half_hours = [0] * 48
    clean_intervals = []

    for item in outages_list:
        text = item.strip()
        clean_intervals.append(text)
        matches = re.findall(r"(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})", text)
        for start_h, start_m, end_h, end_m in matches:
            s_min = int(start_h) * 60 + int(start_m)
            e_min = int(end_h) * 60 + int(end_m)
            if e_min == 0 and s_min > 0:
                e_min = 24 * 60
            for i in range(max(0, s_min // 30), min(48, (e_min + 29) // 30)):
                half_hours[i] = 1

    return half_hours, ", ".join(clean_intervals)


def create_schedule_card(queue_name: str, schedule_date_text: str, half_hours: list[int]) -> io.BytesIO:
    scale = 6
    width, height = 540 * scale, 760 * scale
    img = Image.new("RGB", (width, height), color=(240, 249, 255))
    draw = ImageDraw.Draw(img)
    colors = [(0, 184, 148), (214, 48, 49)]

    font_path_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_path_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        font_queue = ImageFont.truetype(font_path_bold, 22 * scale)
        font_date = ImageFont.truetype(font_path_bold, 20 * scale)
        font_sub = ImageFont.truetype(font_path_reg, 17 * scale)
        font_pill = ImageFont.truetype(font_path_bold, 17 * scale)
        font_legend = ImageFont.truetype(font_path_reg, 17 * scale)
    except OSError:
        font_queue = font_date = font_sub = font_pill = font_legend = ImageFont.load_default()

    off_hours = sum(half_hours) * 0.5

    queue_label = f"Черга {queue_name}"
    queue_y = 18 * scale
    date_y = 18 * scale
    draw.text((30 * scale, queue_y), queue_label, fill=(15, 23, 42), font=font_queue)
    q_bbox = draw.textbbox((30 * scale, queue_y), queue_label, font=font_queue)
    date_x = q_bbox[2] + 10 * scale
    draw.text((date_x, date_y), schedule_date_text, fill=(70, 70, 70), font=font_date)

    draw.text(
        (30 * scale, 60 * scale),
        f"Відключень за добу: {off_hours:g} год.",
        fill=(100, 100, 100),
        font=font_sub,
    )

    col_x = [30 * scale, 280 * scale]
    start_y = 115 * scale
    pill_w = 230 * scale
    pill_h = 22 * scale
    gap_y = 8 * scale
    radius = 8 * scale

    for hour in range(24):
        col = 0 if hour < 12 else 1
        row = hour if hour < 12 else hour - 12
        x0, y0 = col_x[col], start_y + row * (pill_h + gap_y)
        x1, y1 = x0 + pill_w, y0 + pill_h
        mid_x = x0 + pill_w // 2

        st_first, st_second = half_hours[hour * 2], half_hours[hour * 2 + 1]

        if st_first == st_second:
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=colors[st_first])
        else:
            draw.rounded_rectangle(
                [x0, y0, mid_x, y1],
                radius=radius,
                fill=colors[st_first],
                corners=(True, False, False, True),
            )
            draw.rounded_rectangle(
                [mid_x, y0, x1, y1],
                radius=radius,
                fill=colors[st_second],
                corners=(False, True, True, False),
            )
            draw.line([(mid_x, y0), (mid_x, y1)], fill=(255, 255, 255), width=2 * scale)

        time_label = f"{hour:02d}:00 - {(hour + 1):02d}:00"
        bbox = draw.textbbox((0, 0), time_label, font=font_pill)
        draw.text(
            (
                x0 + (pill_w - (bbox[2] - bbox[0])) // 2,
                y0 + (pill_h - (bbox[3] - bbox[1])) // 2 - 2 * scale,
            ),
            time_label,
            fill=(255, 255, 255),
            font=font_pill,
        )

    legend_y = 695 * scale
    cur_x = 30 * scale
    for st, label in [(0, "Світло є"), (1, "Немає")]:
        draw.rounded_rectangle(
            [cur_x, legend_y, cur_x + 24 * scale, legend_y + 24 * scale],
            radius=6 * scale,
            fill=colors[st],
        )
        draw.text(
            (cur_x + 34 * scale, legend_y - 2 * scale),
            label,
            fill=(40, 40, 40),
            font=font_legend,
        )
        cur_x += 185 * scale

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def read_hash(path: str) -> str:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            return ""
    return ""


def write_hash(path: str, value: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)


def send_telegram_photo(queue_name: str, caption: str, image_buf: io.BytesIO) -> bool:
    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    resp = requests.post(
        api_url,
        data={"chat_id": ADMIN_ID, "caption": caption, "parse_mode": "HTML"},
        files={"photo": (f"graph_{queue_name}.png", image_buf, "image/png")},
        timeout=30,
    )
    if resp.status_code == 200:
        return True
    print(f"Помилка Telegram API ({resp.status_code}): {resp.text}")
    return False


def load_tomorrow_payload() -> dict | None:
    if not os.path.exists(TOMORROW_BOT_FILE):
        return None
    try:
        with open(TOMORROW_BOT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def main():
    if not BOT_TOKEN:
        print("Немає токена BOT_TOKEN")
        return

    kyiv_now = get_kyiv_now()
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")

    tmr_data = load_tomorrow_payload()
    if not tmr_data:
        print("Графіка на наступний день ще немає.")
        return

    schedule_date = str(tmr_data.get("schedule_date", "")).strip()
    outages = tmr_data.get("outages") or []
    queue_name = str(tmr_data.get("queue", "5.1"))

    if schedule_date != tomorrow_str or not outages:
        print("Дата в tomorrow_bot.json не відповідає завтрашньому дню або слоти відсутні.")
        return

    half_hours, text_intervals = outages_to_half_hours(outages)
    tomorrow_hash = hashlib.md5(
        f"tomorrow|{schedule_date}|{half_hours}".encode("utf-8")
    ).hexdigest()
    old_tomorrow_hash = read_hash(LAST_TOMORROW_STATE_FILE)

    if tomorrow_hash == old_tomorrow_hash:
        print("Графік на наступний день не змінювався. Відправка не потрібна.")
        return

    display_date = f"на завтра ({schedule_date})"
    image_buf = create_schedule_card(queue_name, display_date, half_hours)
    caption = (
        f"<b>З’явився графік на завтра ({schedule_date})! Черга {queue_name}</b>\n"
        f"Годин без світла: <b>{text_intervals}</b>"
    )

    if send_telegram_photo(queue_name, caption, image_buf):
        write_hash(LAST_TOMORROW_STATE_FILE, tomorrow_hash)
        print("Графік на завтра надіслано в Telegram!")


if __name__ == "__main__":
    main()
