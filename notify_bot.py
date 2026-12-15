import hashlib
import io
import json
import os
import re
from datetime import datetime
import requests
from PIL import Image, ImageDraw, ImageFont

BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_ID = "203088487"
STATE_FILE = "last_5_1_hash.txt"

def outages_to_half_hours(outages_list: list[str]) -> tuple[list[int], str]:
    """Перетворює список інтервалів ['00:00 - 02:00', ...] у масив з 48 слотів."""
    half_hours = [0] * 48
    clean_intervals = []

    for item in outages_list:
        text = str(item).strip()
        clean_intervals.append(text)
        matches = re.findall(r'(\d{1,2}):(\d{2})\s*(?:[-–—]|до)\s*(\d{1,2}):(\d{2})', text)
        for start_h, start_m, end_h, end_m in matches:
            s_min = int(start_h) * 60 + int(start_m)
            e_min = int(end_h) * 60 + int(end_m)
            if e_min == 0 and s_min > 0:
                e_min = 24 * 60
            for i in range(max(0, min(s_min, 1440)) // 30, max(0, min(e_min, 1440)) // 30):
                half_hours[i] = 1

    return half_hours, ", ".join(clean_intervals)

def create_schedule_card(queue_name: str, date_str: str, half_hours: list[int]) -> io.BytesIO:
    width, height = 540, 750
    img = Image.new("RGB", (width, height), color=(248, 249, 250))
    draw = ImageDraw.Draw(img)
    colors = {0: (118, 185, 71), 1: (229, 77, 66)}

    font_path_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_path_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        font_title = ImageFont.truetype(font_path_bold, 26)
        font_sub = ImageFont.truetype(font_path_reg, 18)
        font_pill = ImageFont.truetype(font_path_bold, 17)
        font_legend = ImageFont.truetype(font_path_reg, 17)
    except IOError:
        font_title = font_sub = font_pill = font_legend = ImageFont.load_default()

    off_hours = half_hours.count(1) * 0.5
    draw.text((30, 25), f"Черга {queue_name} • {date_str}", fill=(25, 25, 25), font=font_title)
    draw.text((30, 65), f"Без світла за добу: ~{off_hours:g} год.", fill=(100, 100, 100), font=font_sub)

    col_x = [30, 280]
    start_y, pill_w, pill_h, gap_y, radius = 115, 230, 38, 8, 8

    for hour in range(24):
        col, row = (0, hour) if hour < 12 else (1, hour - 12)
        x0, y0 = col_x[col], start_y + row * (pill_h + gap_y)
        x1, y1 = x0 + pill_w, y0 + pill_h
        mid_x = x0 + pill_w // 2
        st_first, st_second = half_hours[hour * 2], half_hours[hour * 2 + 1]

        if st_first == st_second:
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=colors[st_first])
        else:
            draw.rounded_rectangle([x0, y0, mid_x, y1], radius=radius, fill=colors[st_first], corners=(True, False, False, True))
            draw.rounded_rectangle([mid_x, y0, x1, y1], radius=radius, fill=colors[st_second], corners=(False, True, True, False))
            draw.line([(mid_x, y0), (mid_x, y1)], fill=(255, 255, 255), width=2)

        time_label = f"{hour:02d}:00 - {hour+1:02d}:00"
        bbox = draw.textbbox((0, 0), time_label, font=font_pill)
        draw.text(
            (x0 + (pill_w - (bbox[2] - bbox[0])) // 2, y0 + (pill_h - (bbox[3] - bbox[1])) // 2 - 2),
            time_label, fill=(255, 255, 255), font=font_pill
        )

    legend_y, cur_x = 685, 30
    for st, label in [(0, "Світло є"), (1, "Немає")]:
        draw.rounded_rectangle([cur_x, legend_y, cur_x + 24, legend_y + 24], radius=6, fill=colors[st])
        draw.text((cur_x + 34, legend_y + 2), label, fill=(40, 40, 40), font=font_legend)
        cur_x += 155

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf

def main():
    if not BOT_TOKEN or not os.path.exists("schedule.json"):
        print("Немає токена або файлу schedule.json")
        return

    with open("schedule.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    queue_name = data.get("queue", "5.1")
    updated_at = data.get("updated_at", "")
    # Беремо лише дату без часу для заголовка картинки (наприклад, "15.12.2026")
    date_str = updated_at.split(" ")[0] if updated_at else datetime.now().strftime("%d.%m.%Y")
    outages = data.get("outages", [])

    half_hours, text_intervals = outages_to_half_hours(outages)
    # Рахуємо хеш лише по самих годинах відключень (щоб не спамити при зміні лише часу оновлення updated_at)
    current_hash = hashlib.md5(f"{half_hours}".encode("utf-8")).hexdigest()

    old_hash = ""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            old_hash = f.read().strip()

    if current_hash == old_hash:
        print("Графік відключень не змінився. Відправка не потрібна.")
        return

    image_buf = create_schedule_card(queue_name, date_str, half_hours)
    caption = (
        f"⚡ <b>Графік відключень • Черга {queue_name}</b> ({date_str})\n"
        f"🕒 Години без світла: <b>{text_intervals or 'відключень немає'}</b>"
    )

    resp = requests.post(
        f"https://telegram.org{BOT_TOKEN}/sendPhoto",
        data={"chat_id": ADMIN_ID, "caption": caption, "parse_mode": "HTML"},
        files={"photo": (f"graph_{queue_name}.png", image_buf, "image/png")}
    )

    if resp.status_code == 200:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            f.write(current_hash)
        print("Картинку успішно надіслано!")
    else:
        print(f"Помилка Telegram API: {resp.text}")

if __name__ == "__main__":
    main()
