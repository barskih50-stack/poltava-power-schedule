import hashlib
import io
import json
import os
import re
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

COLOR_ON = "#3f863c"
COLOR_OFF = "#b92b27"


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _normalize_outage_item(item: object) -> str:
    s = str(item or "").strip()
    if not s:
        return ""
    s = re.sub(r"\s*[–—-]\s*", "-", s)
    s = re.sub(r"\s+", "", s)
    return s


def compute_hash(payload: dict) -> str:
    outages_raw = payload.get("outages")
    outages_list = outages_raw if isinstance(outages_raw, list) else []
    normalized_outages = sorted(
        {norm for norm in (_normalize_outage_item(x) for x in outages_list) if norm}
    )
    relevant = {
        "queue": str(payload.get("queue") or "").strip(),
        "schedule_date": str(payload.get("schedule_date") or "").strip(),
        "status": str(payload.get("status") or "").strip(),
        "outages": normalized_outages,
    }
    raw = json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _parse_hm_to_minutes(value: str, is_end: bool = False) -> int | None:
    s = value.strip()
    if s in ("24:00", "24", "24.00"):
        return 1440
    m = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if not m:
        return None
    h = int(m.group(1))
    mins = int(m.group(2))
    if mins >= 60:
        return None
    total = h * 60 + mins
    if is_end and total == 0:
        return 1440
    return max(0, min(1440, total))


def parse_outage_intervals(outages: list[str]) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for item in outages:
        parts = re.split(r"\s*[–—-]\s*", str(item).strip())
        if len(parts) != 2:
            continue
        start_m = _parse_hm_to_minutes(parts[0], is_end=False)
        end_m = _parse_hm_to_minutes(parts[1], is_end=True)
        if start_m is None or end_m is None or end_m <= start_m:
            continue
        intervals.append((start_m, end_m))
    return intervals


def parse_intervals_to_half_hours(outages: list[str]) -> set[int]:
    """Повертає множину індексів слотів 0..47 (кожен слот = 30 хв)."""
    blocked_slots: set[int] = set()
    for start_m, end_m in parse_outage_intervals(outages):
        first_slot = start_m // 30
        last_slot = (end_m - 1) // 30
        for slot in range(max(0, first_slot), min(48, last_slot + 1)):
            blocked_slots.add(slot)
    return blocked_slots


def compute_outage_minutes(outages: list[str]) -> int:
    intervals = sorted(parse_outage_intervals(outages))
    if not intervals:
        return 0
    merged: list[list[int]] = [[intervals[0][0], intervals[0][1]]]
    for start_m, end_m in intervals[1:]:
        last = merged[-1]
        if start_m <= last[1]:
            last[1] = max(last[1], end_m)
        else:
            merged.append([start_m, end_m])
    return sum(end_m - start_m for start_m, end_m in merged)


def format_hours_label(total_minutes: int) -> str:
    hours = total_minutes / 60.0
    if abs(hours - round(hours)) < 1e-9:
        return f"~{int(round(hours))} год."
    if abs(hours * 2 - round(hours * 2)) < 1e-9:
        return f"~{hours:.1f} год.".replace(".0", "")
    return f"~{hours:.1f} год."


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
    box: tuple[float, float, float, float],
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


def draw_split_hour_pill(
    width: int,
    height: int,
    radius: int,
    first_off: bool,
    second_off: bool,
) -> Image.Image:
    """Малює 1 плитку години із заокругленими краями та 30-хвилинним поділом."""
    pill = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(pill)

    left_color = COLOR_OFF if first_off else COLOR_ON
    right_color = COLOR_OFF if second_off else COLOR_ON
    mid = width // 2

    pdraw.rectangle([0, 0, mid, height], fill=left_color)
    pdraw.rectangle([mid, 0, width, height], fill=right_color)

    if first_off != second_off:
        divider_w = max(2, width // 160)
        pdraw.rectangle(
            [mid - divider_w // 2, 0, mid + divider_w // 2 + 1, height],
            fill="#ffffff",
        )

    mask = Image.new("L", (width, height), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([0, 0, width, height], radius=radius, fill=255)

    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    out.paste(pill, (0, 0), mask)
    return out


def render_schedule_card(day_data: dict, is_tomorrow: bool = False) -> bytes | None:
    if Image is None or ImageDraw is None:
        return None

    scale = 3
    width, height = 1080 * scale, 1520 * scale
    img = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(img)

    outages = day_data.get("outages", [])
    blocked_slots = parse_intervals_to_half_hours(outages)
    total_minutes = compute_outage_minutes(outages)
    hours_text = format_hours_label(total_minutes)

    queue = str(day_data.get("queue", "5.1")).strip() or "5.1"
    sched_date = str(day_data.get("schedule_date", "")).strip()

    outer_pad = 64 * scale
    usable_w = width - outer_pad * 2

    title = f"Черга {queue} · {sched_date}".strip(" ·")
    if is_tomorrow:
        title = f"{title} (завтра)"

    font_title = fit_font_size(draw, title, usable_w, 56 * scale, 32 * scale, bold=True)
    subtitle = f"Відключень за добу: {hours_text}"
    font_sub = fit_font_size(draw, subtitle, usable_w, 38 * scale, 24 * scale, bold=False)

    title_y = 64 * scale
    draw.text((outer_pad, title_y), title, fill="#111827", font=font_title)
    t_bbox = draw.textbbox((outer_pad, title_y), title, font=font_title)

    sub_y = t_bbox[3] + 16 * scale
    draw.text((outer_pad, sub_y), subtitle, fill="#6b7280", font=font_sub)
    s_bbox = draw.textbbox((outer_pad, sub_y), subtitle, font=font_sub)

    legend_h = 64 * scale
    legend_gap_top = 40 * scale
    bottom_pad = 64 * scale

    grid_top = s_bbox[3] + 40 * scale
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

        first_off = (h * 2) in blocked_slots
        second_off = (h * 2 + 1) in blocked_slots

        pill = draw_split_hour_pill(
            width=col_w,
            height=row_h,
            radius=16 * scale,
            first_off=first_off,
            second_off=second_off,
        )
        img.paste(pill, (x0, y0), pill)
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
        fill=COLOR_ON,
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
        fill=COLOR_OFF,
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
        re.sub(r"\s*[-–—]\s*", " – ", str(x).strip())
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
        try:
            send_telegram_message(caption)
            state_path.write_text(new_hash + "\n", encoding="utf-8")
            print(f"{label} fallback text notification sent.")
        except Exception as text_exc:
            print(f"Failed to send {label} fallback notification: {text_exc}")


def main() -> None:
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TG_BOT_TOKEN/BOT_TOKEN or TG_CHAT_ID; skipping Telegram notification.")
        return

    schedule = load_json(SCHEDULE_PATH)
    dashboard = load_json(DASHBOARD_PATH)

    today_data = schedule.get("today") if isinstance(schedule.get("today"), dict) else {}
    if not today_data and isinstance(dashboard.get("today"), dict):
        today_data = dashboard.get("today")
    if not today_data and "outages" in dashboard:
        today_data = dashboard

    tomorrow_data = schedule.get("tomorrow") if isinstance(schedule.get("tomorrow"), dict) else {}
    if not tomorrow_data and isinstance(dashboard.get("tomorrow"), dict):
        tomorrow_data = dashboard.get("tomorrow")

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
