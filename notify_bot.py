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
HOUSE_QUEUE = "5.1"
STATE_FILE = "last_5_1_hash.txt"


def intervals_to_half_hours(data_item) -> tuple[list[int], str]:
    if isinstance(data_item, list) and len(data_item) == 48:
        half_hours = [1 if x == 1 else 0 for x in data_item]
        ranges = []
        start = None
        for i, val in enumerate(half_hours + [0]):
            if val == 1 and start is None:
                start = i
            elif val == 0 and start is not None:
                h1, m1 = divmod(start * 30, 60)
                h2, m2 = divmod(i * 30, 60)
                ranges.append(f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}")
                start = None
        return half_hours, ", ".join(ranges)

    text = str(data_item)
    half_hours = [0] * 48
    matches = re.findall(r'(\d{1,2}):(\d{2})\s*(?:[-–—]|до)\s*(\d{1,2}):(\d{2})', text)
    for start_h, start_m, end_h, end_m in matches:
        s_min = int(start_h) * 60 + int(start_m)
        e_min = int(end_h) * 60 + int(end_m)
        if e_min == 0 and s_min > 0:
            e_min = 24 * 60
        for i in range(max(0, min(s_min, 1440)) // 30, max(0, min(e_min, 1440)) // 30):
            half_hours[i] = 1
    return half_hours, text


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

    date_str = data.get("date", datetime.now().strftime("%d.%m.%Y"))
    queues = data.get("queues", data)
    queue_data = queues.get(HOUSE_QUEUE)

    if queue_data is None:
        print(f"Чергу {HOUSE_QUEUE} не знайдено у schedule.json")
        return

    half_hours, text_intervals = intervals_to_half_hours(queue_data)
    current_hash = hashlib.md5(f"{date_str}:{half_hours}".encode("utf-8")).hexdigest()

    old_hash = ""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            old_hash = f.read().strip()

    if current_hash == old_hash:
        print("Графік для 5.1 не змінився. Відправка не потрібна.")
        return

    image_buf = create_schedule_card(HOUSE_QUEUE, date_str, half_hours)
    caption = (
        f"⚡ <b>Графік відключень • Черга {HOUSE_QUEUE}</b> ({date_str})\n"
        f"🕒 Години без світла: <b>{text_intervals or 'відключень немає'}</b>"
    )

    resp = requests.post(
        f"https://telegram.org{BOT_TOKEN}/sendPhoto",
        data={"chat_id": ADMIN_ID, "caption": caption, "parse_mode": "HTML"},
        files={"photo": (f"graph_{HOUSE_QUEUE}.png", image_buf, "image/png")}
    )

    if resp.status_code == 200:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            f.write(current_hash)
        print("Картинку успішно надіслано!")
    else:
        print(f"Помилка Telegram API: {resp.text}")


if __name__ == "__main__":
    main()
