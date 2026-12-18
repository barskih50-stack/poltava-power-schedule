import hashlib
import io
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None

ROOT = Path(__file__).resolve().parent
SCHEDULE_PATH = ROOT / "schedule.json"
DASHBOARD_PATH = ROOT / "dashboard.json"

STATE_TODAY_HASH = ROOT / "last_today_hash.txt"
STATE_TOMORROW_HASH = ROOT / "last_tomorrow_hash.txt"

BOT_TOKEN = (
    os.environ.get("TG_BOT_TOKEN", "").strip()
    or os.environ.get("BOT_TOKEN", "").strip()
)
CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def compute_hash(payload: dict) -> str:
    relevant = {
        "queue": payload.get("queue"),
        "schedule_date": payload.get("schedule_date"),
        "status": payload.get("status"),
        "outages": payload.get("outages", []),
    }
    raw = json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def parse_intervals_to_hours(outages: list[str]) -> set[int]:
    blocked_hours: set[int] = set()
    for item in outages:
        parts = item.replace("–", "-").replace("—", "-").split("-")
        if len(parts) != 2:
            continue
        try:
            h1, _ = [int(x) for x in parts[0].strip().split(":")]
            h2, m2 = [int(x) for x in parts[1].strip().split(":")]
        except ValueError:
            continue
        start_h = h1
        end_h = h2 if m2 == 0 else min(24, h2 + 1)
        for h in range(max(0, start_h), min(24, end_h)):
            blocked_hours.add(h)
    return blocked_hours


def load_font(size: int, bold: bool = False):
    if ImageFont is None:
        return None
    candidates = (
        [
            str(ROOT / "DejaVuSans-Bold.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ]
        if bold
        else [
            str(ROOT / "DejaVuSans.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def draw_centered_text(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    text: str,
    font,
    fill: str,
) -> None:
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2
    try:
        draw.text((cx, cy), text, fill=fill, font=font, anchor="mm")
    except TypeError:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((cx - tw / 2, cy - th / 2 - bbox[1]), text, fill=fill, font=font)


def fit_font_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    bold: bool,
):
    size = start_size
    while size > min_size:
        font = load_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size -= 4
    return load_font(min_size, bold=bold)


def render_schedule_card(day_data: dict, is_tomorrow: bool = False) -> bytes | None:
    if Image is None or ImageDraw is None:
        return None

    scale = 3
    width, height = 1080 * scale, 1520 * scale
    img = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(img)

    outages = day_data.get("outages", [])
    blocked = parse_intervals_to_hours(outages)
    outage_hours = len(blocked)

    queue = str(day_data.get("queue", "5.1")).strip() or "5.1"
    sched_date = str(day_data.get("schedule_date", "")).strip()

    outer_pad = 64 * scale
    usable_w = width - outer_pad * 2

    title = f"Черга {queue} · {sched_date}".strip(" ·")
    if is_tomorrow:
        title = f"{title} (завтра)"

    font_title = fit_font_size(draw, title, usable_w, 56 * scale, 32 * scale, bold=True)
    subtitle = f"Відключень за добу: ~{outage_hours} год."
    font_sub = fit_font_size(draw, subtitle, usable_w, 38 * scale, 24 * scale, bold=False)

    title_y = 68 * scale
    draw.text((outer_pad, title_y), title, fill="#111827", font=font_title)
    t_bbox = draw.textbbox((outer_pad, title_y), title, font=font_title)

    sub_y = t_bbox[3] + 18 * scale
    draw.text((outer_pad, sub_y), subtitle, fill="#6b7280", font=font_sub)
    s_bbox = draw.textbbox((outer_pad, sub_y), subtitle, font=font_sub)

    legend_h = 64 * scale
    legend_gap_top = 42 * scale
    bottom_pad = 68 * scale

    grid_top = s_bbox[3] + 44 * scale
    grid_bottom = height - bottom_pad - legend_h - legend_gap_top
    grid_h = grid_bottom - grid_top

    gap_x = 42 * scale
    gap_y = 14 * scale
    col_w = (usable_w - gap_x) // 2
    row_h = max(48 * scale, (grid_h - gap_y * 11) // 12)

    total_grid_h = row_h * 12 + gap_y * 11
    grid_top += max(0, (grid_h - total_grid_h) // 2)

    font_cell = fit_font_size(
        draw, "00:00 - 24:00", col_w - 36 * scale, 34 * scale, 20 * scale, bold=True
    )

    for h in range(24):
        col = 0 if h < 12 else 1
        row = h % 12
        x0 = outer_pad + col * (col_w + gap_x)
        y0 = grid_top + row * (row_h + gap_y)
        x1 = x0 + col_w
        y1 = y0 + row_h

        fill = "#b92b27" if h in blocked else "#3f863c"
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16 * scale, fill=fill)
        draw_centered_text(
            draw, (x0, y0, x1, y1), f"{h:02d}:00 - {h + 1:02d}:00", font_cell, "#ffffff"
        )

    legend_y = grid_top + total_grid_h + legend_gap_top
    box_size = 56 * scale
    font_legend = fit_font_size(
        draw, "Світло є", col_w - box_size - 40 * scale, 38 * scale, 22 * scale, bold=False
    )

    left_label = "Світло є"
    l_bbox = draw.textbbox((0, 0), left_label, font=font_legend)
    left_group_w = box_size + 22 * scale + (l_bbox[2] - l_bbox[0])
    left_start = outer_pad + (col_w - left_group_w) / 2
    draw.rounded_rectangle(
        [left_start, legend_y, left_start + box_size, legend_y + box_size],
        radius=12 * scale,
        fill="#3f863c",
    )
    draw_centered_text(
        draw,
        (left_start + box_size + 22 * scale, legend_y, outer_pad + col_w, legend_y + box_size),
        left_label,
        font_legend,
        "#111827",
    )

    right_col_x0 = outer_pad + col_w + gap_x
    right_label = "Немає"
    r_bbox = draw.textbbox((0, 0), right_label, font=font_legend)
    right_group_w = box_size + 22 * scale + (r_bbox[2] - r_bbox[0])
    right_start = right_col_x0 + (col_w - right_group_w) / 2
    draw.rounded_rectangle(
        [right_start, legend_y, right_start + box_size, legend_y + box_size],
        radius=12 * scale,
        fill="#b92b27",
    )
    draw_centered_text(
        draw,
        (right_start + box_size + 22 * scale, legend_y, right_col_x0 + col_w, legend_y + box_size),
        right_label,
        font_legend,
        "#111827",
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def send_telegram_message(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({"chat_id": CHAT_ID, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def send_telegram_photo(image_bytes: bytes, caption: str) -> None:
    boundary = "----PoltavaScheduleBoundary"
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"

    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{CHAT_ID}\r\n".encode("utf-8"),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption}\r\n".encode("utf-8"),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"schedule.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n"
        ).encode("utf-8")
        + image_bytes
        + b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def format_caption(day_data: dict, heading: str, is_tomorrow: bool = False) -> str:
    queue = str(day_data.get("queue", "5.1")).strip() or "5.1"
    sched_date = str(day_data.get("schedule_date", "")).strip()
    outages = [
        str(x).replace("-", " – ").strip()
        for x in day_data.get("outages", [])
        if str(x).strip()
    ]

    if is_tomorrow:
        header = f"{heading} {sched_date}".strip()
        if queue:
            header = f"{header} (черга {queue})"
    else:
        header = f"{heading} · {sched_date}".strip(" ·")
        if queue:
            header = f"{header} (черга {queue})"

    outages_line = ", ".join(outages) if outages else "дані відсутні"
    caption = f"{header}\nСвітла немає: {outages_line}"
    return caption[:1024]


def notify_day(
    day_data: dict,
    state_path: Path,
    heading: str,
    label: str,
    is_tomorrow: bool = False,
) -> None:
    outages = day_data.get("outages", [])
    if not outages:
        print(f"{label} not published yet; skipping notification.")
        return

    new_hash = compute_hash(day_data)
    old_hash = state_path.read_text(encoding="utf-8").strip() if state_path.exists() else ""
    if new_hash == old_hash:
        print(f"{label} unchanged; no Telegram message.")
        return

    caption = format_caption(day_data, heading, is_tomorrow=is_tomorrow)
    card = render_schedule_card(day_data, is_tomorrow=is_tomorrow)
    try:
        if card:
            send_telegram_photo(card, caption)
        else:
            send_telegram_message(caption)
        state_path.write_text(new_hash + "\n", encoding="utf-8")
        print(f"{label} notification sent.")
    except Exception as exc:
        print(f"Failed to send {label} photo notification: {exc}")
        send_telegram_message(caption)
        state_path.write_text(new_hash + "\n", encoding="utf-8")


def main() -> None:
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TG_BOT_TOKEN/BOT_TOKEN or TG_CHAT_ID; skipping Telegram notification.")
        return

    schedule = load_json(SCHEDULE_PATH)
    dashboard = load_json(DASHBOARD_PATH)

    today_data = schedule.get("today") if isinstance(schedule.get("today"), dict) else dashboard
    tomorrow_data = schedule.get("tomorrow") if isinstance(schedule.get("tomorrow"), dict) else {}

    if isinstance(today_data, dict) and today_data:
        notify_day(
            today_data,
            STATE_TODAY_HASH,
            "Оновлення графіку на сьогодні",
            "TODAY",
            is_tomorrow=False,
        )

    if isinstance(tomorrow_data, dict) and tomorrow_data:
        notify_day(
            tomorrow_data,
            STATE_TOMORROW_HASH,
            "Графік на завтра",
            "TOMORROW",
            is_tomorrow=True,
        )


if __name__ == "__main__":
    main()
