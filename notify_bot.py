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
ADMIN_ID = "203088487"
STATE_FILE = "last_5_1_hash.txt"
TOMORROW_STATE_FILE = "last_tomorrow_hash.txt"


def get_kyiv_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=2)


def outages_to_half_hours(outages_list: list[str]) -> tuple[list[int], str]:
    half_hours = [0] * 48
    clean_intervals = []

    for item in outages_list:
        text = str(item).strip()
        clean_intervals.append(text)
        matches = re.findall(
            r"(\d{1,2}):(\d{2})\s*(?:[-–—]|до)\s*(\d{1,2}):(\d{2})", text
        )
        for start_h, start_m, end_h, end_m in matches:
            s_min = int(start_h) * 60 + int(start_m)
            e_min = int(end_h) * 60 + int(end_m)
            if e_min == 0 and s_min > 0:
                e_min = 24 * 60
            for i in range(
                max(0, min(s_min, 1440)) // 30, max(0, min(e_min, 1440)) // 30
            ):
                half_hours[i] = 1

    return half_hours, ", ".join(clean_intervals)


def resolve_day_label(
    schedule_date: str | None, updated_at: str, kyiv_now: datetime
) -> tuple[str, str, bool]:
    """
    Повертає (day_label, display_date, is_tomorrow).
    """
    today_str = kyiv_now.strftime("%d.%m.%Y")
    tomorrow_str = (kyiv_now + timedelta(days=1)).strftime("%d.%m.%Y")

    clean_date = (schedule_date or "").strip()
    if clean_date == tomorrow_str:
        return "на завтра", clean_date, True
    if clean_date == today_str:
        return "сьогодні", clean_date, False
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", clean_date):
        return clean_date, clean_date, False

    fallback_date = updated_at.split(" ")[0].strip() if updated_at else today_str
    return "оновлений", fallback_date or today_str, False


def create_schedule_card(
    queue_name: str, header_info: str, half_hours: list[int]
) -> io.BytesIO:
    # Якість у 2 рази вища за попередню (scale=4 -> 2160x3040)
    scale = 4
    width, height = 540 * scale, 760 * scale
    img = Image.new("RGB", (width, height), color=(248, 249, 250))
    draw = ImageDraw.Draw(img)
    # Трішки темніші зелений (світло є) та червоний (немає)
    colors = {0: (84, 142, 46), 1: (188, 50, 42)}

    font_path_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_path_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        font_title = ImageFont.truetype(font_path_bold, 22 * scale)
        font_sub = ImageFont.truetype(font_path_reg, 18 * scale)
        font_pill = ImageFont.truetype(font_path_bold, 17 * scale)
        font_legend = ImageFont.truetype(font_path_reg, 17 * scale)
    except IOError:
        font_title = font_sub = font_pill = font_legend = ImageFont.load_default()

    off_hours = half_hours.count(1) * 0.5
    draw.text(
        (30 * scale, 25 * scale),
        f"Черга {queue_name} • {header_info}",
        fill=(25, 25, 25),
        font=font_title,
    )
    draw.text(
        (30 * scale, 65 * scale),
        f"Без світла за добу: ~{off_hours:g} год.",
        fill=(100, 100, 100),
        font=font_sub,
    )

    col_x = [30 * scale, 280 * scale]
    start_y = 115 * scale
    pill_w = 230 * scale
    pill_h = 38 * scale
    gap_y = 8 * scale
    radius = 8 * scale

    for hour in range(24):
        col, row = (0, hour) if hour < 12 else (1, hour - 12)
        x0, y0 = col_x[col], start_y + row * (pill_h + gap_y)
        x1, y1 = x0 + pill_w, y0 + pill_h
        mid_x = x0 + pill_w // 2

        st_first, st_second = half_hours[hour * 2], half_hours[hour * 2 + 1]

        if st_first == st_second:
            draw.rounded_rectangle(
                [x0, y0, x1, y1], radius=radius, fill=colors[st_first]
            )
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
            draw.line(
                [(mid_x, y0), (mid_x, y1)], fill=(255, 255, 255), width=2 * scale
            )

        time_label = f"{hour:02d}:00 - {hour+1:02d}:00"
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
            (cur_x + 34 * scale, legend_y + 2 * scale),
            label,
            fill=(40, 40, 40),
            font=font_legend,
        )
        cur_x += 165 * scale

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def read_hash(path: str) -> str:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def write_hash(path: str, value: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)


def send_telegram_photo(
    queue_name: str, caption: str, image_buf: io.BytesIO
) -> bool:
    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    resp = requests.post(
        api_url,
        data={"chat_id": ADMIN_ID, "caption": caption, "parse_mode": "HTML"},
        files={"photo": (f"graph_{queue_name}.png", image_buf, "image/png")},
        timeout=30,
    )
    if resp.status_code == 200:
        return True
    print(f"Помилка Telegram API: {resp.status_code} {resp.text}")
    return False


def main():
    if not BOT_TOKEN or not os.path.exists("schedule.json"):
        print("Немає токена або файлу schedule.json")
        return

    with open("schedule.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    queue_name = data.get("queue", "5.1")
    schedule_date = data.get("schedule_date")
    updated_at = data.get("updated_at", "")
    outages = data.get("outages", [])

    kyiv_now = get_kyiv_now()
    day_label, display_date, is_tomorrow = resolve_day_label(
        schedule_date, updated_at, kyiv_now
    )

    half_hours, text_intervals = outages_to_half_hours(outages)

    # 1. Окрема перевірка та відправка при виявленні / зміні графіка на завтра
    if is_tomorrow:
        tomorrow_hash = hashlib.md5(
            f"tomorrow:{display_date}:{half_hours}".encode("utf-8")
        ).hexdigest()
        old_tomorrow_hash = read_hash(TOMORROW_STATE_FILE)

        if tomorrow_hash != old_tomorrow_hash:
            image_buf = create_schedule_card(
                queue_name, f"на завтра • {display_date}", half_hours
            )
            caption = (
                f"📅 <b>Виявлено графік на завтра ({display_date}) • Черга {queue_name}</b>\n"
                f"🔌 Години без світла: <b>{text_intervals or 'відключень немає'}</b>"
            )
            if send_telegram_photo(queue_name, caption, image_buf):
                write_hash(TOMORROW_STATE_FILE, tomorrow_hash)
                write_hash(STATE_FILE, tomorrow_hash)
                print("Графік на завтра надіслано в Telegram!")
            return

    # 2. Загальна перевірка на зміну графіка (без напису "Графік на сьогодні" на картці)
    current_hash = hashlib.md5(
        f"{day_label}:{display_date}:{half_hours}".encode("utf-8")
    ).hexdigest()
    old_hash = read_hash(STATE_FILE)

    if current_hash == old_hash:
        print("Графік відключень не змінився. Відправка не потрібна.")
        return

    title_line = display_date
    if day_label == "сьогодні":
        caption_top = f"📅 <b>Графік ({display_date}) • Черга {queue_name}</b>"
    elif day_label == "оновлений":
        caption_top = f"🔄 <b>Оновлений графік ({display_date}) • Черга {queue_name}</b>"
    else:
        caption_top = f"📅 <b>Графік на {display_date} • Черга {queue_name}</b>"

    image_buf = create_schedule_card(queue_name, title_line, half_hours)
    caption = (
        f"{caption_top}\n"
        f"🔌 Години без світла: <b>{text_intervals or 'відключень немає'}</b>"
    )

    if send_telegram_photo(queue_name, caption, image_buf):
        write_hash(STATE_FILE, current_hash)
        print("Графік успішно надіслано в Telegram!")


if __name__ == "__main__":
    main()
