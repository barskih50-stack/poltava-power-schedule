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


def render_schedule_card(day_data: dict, title_prefix: str = "") -> bytes | None:
    if Image is None or ImageDraw is None:
        return None

    scale = 3
    outages = day_data.get("outages", [])
    blocked = parse_intervals_to_hours(outages)
    outage_hours = len(blocked)

    width, height = 1080 * scale, 1520 * scale
    img = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(img)

    font_title = load_font(56 * scale, bold=True)
    font_sub = load_font(38 * scale, bold=False)
    font_cell = load_font(36 * scale, bold=True)
    font_legend = load_font(38 * scale, bold=False)

    queue = day_data.get("queue", "5.1")
    sched_date = day_data.get("schedule_date", "")

    header_text = f"Черга {queue} · {sched_date}".strip(" ·")
    if title_prefix and "зміни" not in title_prefix.lower():
        header_text = f"{header_text} ({title_prefix})"

    draw.text((54 * scale, 48 * scale), header_text, fill="#111827", font=font_title)
    draw.text(
        (54 * scale, 128 * scale),
        f"Відключень за добу: ~{outage_hours} год.",
        fill="#6b7280",
        font=font_sub,
    )

    margin_x = 54 * scale
    gap_x = 44 * scale
    col_w = (width - margin_x * 2 - gap_x) // 2
    row_h = 84 * scale
    gap_y = 18 * scale
    start_y = 225 * scale

    for h in range(24):
        col = 0 if h < 12 else 1
        row = h % 12
        x0 = margin_x + col * (col_w + gap_x)
        y0 = start_y + row * (row_h + gap_y)
        x1 = x0 + col_w
        y1 = y0 + row_h

        is_off = h in blocked
        fill = "#b92b27" if is_off else "#3f863c"
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16 * scale, fill=fill)

        label = f"{h:02d}:00 - {h + 1:02d}:00"
        bbox = draw.textbbox((0, 0), label, font=font_cell)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            (x0 + (col_w - tw) / 2, y0 + (row_h - th) / 2 - 2 * scale),
            label,
            fill="#ffffff",
            font=font_cell,
        )

    legend_y = start_y + 12 * (row_h + gap_y) + 32 * scale
    box_size = 54 * scale

    draw.rounded_rectangle(
        [margin_x, legend_y, margin_x + box_size, legend_y + box_size],
        radius=12 * scale,
        fill="#3f863c",
    )
    draw.text(
        (margin_x + box_size + 24 * scale, legend_y + 4 * scale),
        "Світло є",
        fill="#111827",
        font=font_legend,
    )

    right_x = margin_x + col_w + gap_x
    draw.rounded_rectangle(
        [right_x, legend_y, right_x + box_size, legend_y + box_size],
        radius=12 * scale,
        fill="#b92b27",
    )
    draw.text(
        (right_x + box_size + 24 * scale, legend_y + 4 * scale),
        "Немає",
        fill="#111827",
        font=font_legend,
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


def format_caption(day_data: dict, prefix: str) -> str:
    queue = day_data.get("queue", "5.1")
    sched_date = day_data.get("schedule_date", "")
    outages = day_data.get("outages", [])
    source = day_data.get("source", "cache")
    lines = [f"{prefix} (черга {queue}, {sched_date}):"]
    if outages:
        lines.extend(f"• {slot}" for slot in outages)
    else:
        lines.append("• Дані відсутні")
    lines.append(f"Джерело: {source}")
    return "\n".join(lines)


def notify_day(
    day_data: dict, state_path: Path, prefix: str, label: str, card_title: str = ""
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

    caption = format_caption(day_data, prefix)
    card = render_schedule_card(day_data, title_prefix=card_title)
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
        notify_day(today_data, STATE_TODAY_HASH, "⚡ Зміни в графіку", "TODAY", card_title="")

    if isinstance(tomorrow_data, dict) and tomorrow_data:
        notify_day(
            tomorrow_data,
            STATE_TOMORROW_HASH,
            "📅 Графік на завтра",
            "TOMORROW",
            card_title="завтра",
        )


if __name__ == "__main__":
    main()
