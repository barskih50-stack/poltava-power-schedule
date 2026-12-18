def parse_intervals_to_hours(outages: list[str]) -> set[int]:
    blocked_hours: set[int] = set()
    for item in outages:
        parts = item.replace("–", "-").replace("—", "-").split("-")
        if len(parts) != 2:
            continue
        try:
            h1, m1 = [int(x) for x in parts[0].strip().split(":")]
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

    outages = day_data.get("outages", [])
    blocked = parse_intervals_to_hours(outages)
    outage_hours = len(blocked)

    width, height = 1080, 1520
    img = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(img)

    font_title = load_font(56, bold=True)
    font_sub = load_font(38, bold=False)
    font_cell = load_font(36, bold=True)
    font_legend = load_font(38, bold=False)

    queue = day_data.get("queue", "5.1")
    sched_date = day_data.get("schedule_date", "")

    header_text = f"Черга {queue} · {sched_date}".strip(" ·")
    if title_prefix and "зміни" not in title_prefix.lower():
        header_text = f"{header_text} ({title_prefix})"

    draw.text((54, 48), header_text, fill="#111827", font=font_title)
    draw.text(
        (54, 128),
        f"Відключень за добу: ~{outage_hours} год.",
        fill="#6b7280",
        font=font_sub,
    )

    margin_x = 54
    gap_x = 44
    col_w = (width - margin_x * 2 - gap_x) // 2
    row_h = 84
    gap_y = 18
    start_y = 225

    for h in range(24):
        col = 0 if h < 12 else 1
        row = h % 12
        x0 = margin_x + col * (col_w + gap_x)
        y0 = start_y + row * (row_h + gap_y)
        x1 = x0 + col_w
        y1 = y0 + row_h

        is_off = h in blocked
        fill = "#b92b27" if is_off else "#3f863c"
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=fill)

        label = f"{h:02d}:00 - {h + 1:02d}:00"
        bbox = draw.textbbox((0, 0), label, font=font_cell)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            (x0 + (col_w - tw) / 2, y0 + (row_h - th) / 2 - 2),
            label,
            fill="#ffffff",
            font=font_cell,
        )

    legend_y = start_y + 12 * (row_h + gap_y) + 32
    box_size = 54

    draw.rounded_rectangle(
        [margin_x, legend_y, margin_x + box_size, legend_y + box_size],
        radius=12,
        fill="#3f863c",
    )
    draw.text(
        (margin_x + box_size + 24, legend_y + 4),
        "Світло є",
        fill="#111827",
        font=font_legend,
    )

    right_x = margin_x + col_w + gap_x
    draw.rounded_rectangle(
        [right_x, legend_y, right_x + box_size, legend_y + box_size],
        radius=12,
        fill="#b92b27",
    )
    draw.text(
        (right_x + box_size + 24, legend_y + 4),
        "Немає",
        fill="#111827",
        font=font_legend,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
