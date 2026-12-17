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

LAST_TODAY_STATE_FILE = "last_today_hash.txt"
LAST_TOMORROW_STATE_FILE = "last_tomorrow_hash.txt"
TODAY_DASHBOARD_FILE = "dashboard.json"
TOMORROW_BOT_FILE = "tomorrow_bot.json"

# Фіксований розмір картки: 540 * 6 x 760 * 6 = 3240 x 4560 px
CARD_BASE_W = 540
CARD_BASE_H = 760
CARD_SCALE = 6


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
    s = CARD_SCALE
    width = CARD_BASE_W * s
    height = CARD_BASE_H * s

    bg_color = (243, 244, 246)
    title_color = (17, 24, 39)
    sub_color = (107, 114, 128)
    legend_text_color = (31, 41, 55)
    divider_color = (255, 255, 255)
    text_white = (255, 255, 255)

    # 0 = світло є (зелений), 1 = немає (червоний)
    colors = [
        (75, 139, 59),
        (184, 46, 38),
    ]

    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    font_path_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_path_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        font_queue = ImageFont.truetype(font_path_bold, 25 * s)
        font_date = ImageFont.truetype(font_path_bold, 25 * s)
        font_sub = ImageFont.truetype(font_path_reg, 18 * s)
        font_pill = ImageFont.truetype(font_path_bold, 17 * s)
        font_legend = ImageFont.truetype(font_path_reg, 18 * s)
    except OSError:
        font_queue = font_date = font_sub = font_pill = font_legend = ImageFont.load_default()

    off_hours = sum(half_hours) * 0.5
    off_hours_str = f"{int(off_hours)}" if off_hours.is_integer() else f"{off_hours:g}"

    left_x = 24 * s
    header_y = 22 * s
    queue_text = f"Черга {queue_name}"
    sep_text = " · "

    draw.text((left_x, header_y), queue_text, fill=title_color, font=font_queue)
    q_box = draw.textbbox((left_x, header_y), queue_text, font=font_queue)

    sep_x = q_box[2]
    draw.text((sep_x, header_y), sep_text, fill=title_color, font=font_queue)
    s_box = draw.textbbox((sep_x, header_y), sep_text, font=font_queue)

    date_x = s_box[2]
    draw.text((date_x, header_y), schedule_date_text, fill=title_color, font=font_date)

    draw.text(
        (left_x, 62 * s),
        f"Відключень за добу: ~{off_hours_str} год.",
        fill=sub_color,
        font=font_sub,
    )

    col_x = [24 * s, 278 * s]
    start_y = 104 * s
    pill_w = 238 * s
    pill_h = 43 * s
    gap_y = 7 * s
    radius = 10 * s

    for hour in range(24):
        col = 0 if hour < 12 else 1
        row = hour if hour < 12 else hour - 12

        x0 = col_x[col]
        y0 = start_y + row * (pill_h + gap_y)
        x1 = x0 + pill_w
        y1 = y0 + pill_h
        mid_x = x0 + pill_w // 2

        st_first = half_hours[hour * 2]
        st_second = half_hours[hour * 2 + 1]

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
            draw.line([(mid_x, y0), (mid_x, y1)], fill=divider_color, width=max(2, 2 * s))

        time_label = f"{hour:02d}:00 - {(hour + 1):02d}:00"
        t_box = draw.textbbox((0, 0), time_label, font=font_pill)
        t_w = t_box[2] - t_box[0]
        t_h = t_box[3] - t_box[1]
        draw.text(
            (
                x0 + (pill_w - t_w) // 2 - t_box[0],
                y0 + (pill_h - t_h) // 2 - t_box[1],
            ),
            time_label,
            fill=text_white,
            font=font_pill,
        )

    legend_y = 716 * s
    sq_size = 22 * s
    items = [
        (0, "Світло є", 24 * s),
        (1, "Немає", 278 * s),
    ]
    for st, label, lx in items:
        draw.rounded_rectangle(
            [lx, legend_y, lx + sq_size, legend_y + sq_size],
            radius=6 * s,
            fill=colors[st],
        )
        l_box = draw.textbbox((0, 0), label, font=font_legend)
        l_h = l_box[3] - l_box[1]
        draw.text(
            (lx + sq_size + 12 * s, legend_y + (sq_size - l_h) // 2 - l_box[1]),
            label,
            fill=legend_text_color,
            font=font_legend,
        )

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


def load_json_file(path: str) -> dict | None:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def check_and_notify(
    file_path: str,
    state_file: str,
    expected_date: str,
    label: str,
    hash_prefix: str,
) -> None:
    data = load_json_file(file_path)
    if not data:
        print(f"Файлу {file_path} ще немає ({label}).")
        return

    schedule_date = str(data.get("schedule_date", "")).strip()
    outages = data.get("outages") or []
    queue_name = str(data.get("queue", "5.1"))

    if schedule_date != expected_date or not outages:
        print(f"Дата у {file_path} не відповідає {expected_date} або слоти відсутні.")
        return

    half_hours, text_intervals = outages_to_half_hours(outages)
    new_hash = hashlib.md5(
        f"{hash_prefix}|{schedule_date}|{half_hours}".encode("utf-8")
    ).hexdigest()
    old_hash = read_hash(state_file)

    if new_hash == old_hash:
        print(f"Графік ({label}) не змінювався. Відправка не потрібна.")
        return

    image_buf = create_schedule_card(queue_name, schedule_date, half_hours)
    caption = (
        f"<b>{label} · {schedule_date} (черга {queue_name})</b>\n"
        f"Світла немає: <b>{text_intervals}</b>"
    )

    if send_telegram_photo(queue_name, caption, image_buf):
        write_hash(state_file, new_hash)
        print(f"{label} надіслано в Telegram!")


def main():
    if not BOT_TOKEN:
        print("Немає токена BOT_TOKEN")
        return

    kyiv_now = get_kyiv_now()
    today_str = kyiv_now.strftime("%d.%m.%Y")
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")

    # 1. Перевіряємо оновлення графіка на сьогодні
    check_and_notify(
        file_path=TODAY_DASHBOARD_FILE,
        state_file=LAST_TODAY_STATE_FILE,
        expected_date=today_str,
        label="Оновлено графік на сьогодні",
        hash_prefix="today",
    )

    # 2. Перевіряємо графік на завтра
    check_and_notify(
        file_path=TOMORROW_BOT_FILE,
        state_file=LAST_TOMORROW_STATE_FILE,
        expected_date=tomorrow_str,
        label="Графік на завтра",
        hash_prefix="tomorrow",
    )


if __name__ == "__main__":
    main()
