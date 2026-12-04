import calendar
import datetime
import json
import math
import os
import requests
from google.oauth2 import service_account
from googleapiclient.discovery import build
from PIL import Image, ImageDraw, ImageFont

try:
    import zoneinfo
except ImportError:
    zoneinfo = None

# --- BRAND & CATEGORY CONFIG ---
BRAND_PURPLE_DARK = (10, 2, 20, 255)
BRAND_PURPLE_LIGHT = (40, 15, 60, 255)

NEON_PURPLE_GLOW = (180, 50, 255, 255)      # Default streams & events
ACCENT_GOLD_GLOW = (218, 165, 32, 255)      # Today highlight & month header
DISCORD_EVENT_COLOR = (45, 212, 255, 255)   # Discord-only (e.g., Squishmas Watch Party)
JB_STREAM_COLOR = (255, 70, 180, 255)       # JB solo streams
GREY_DIM_COLOR = (145, 145, 165, 255)       # NO STREAM / muted items

TIMEZONE_NAME = "America/Los_Angeles"
SAVE_PATH = "out.png"
ID_FILE = "message_id.txt"
BG_PATH = "bg.png"

CREDS_JSON = os.getenv("GOOGLE_CREDS_JSON")
WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
ALERT_WEBHOOK_URL = os.getenv("ALERT_WEBHOOK_URL")
CALENDAR_ID = "9ead18f5408c70117b9a32e804a3b4f1178d95f19abbc240e6220674fdf52ea1@group.calendar.google.com"

calendar.setfirstweekday(calendar.SUNDAY)


def get_local_tz():
    if zoneinfo:
        try:
            return zoneinfo.ZoneInfo(TIMEZONE_NAME)
        except Exception:
            pass
    return datetime.timezone(datetime.timedelta(hours=-8))


def get_local_now():
    return datetime.datetime.now(get_local_tz())


def send_failure_alert(error_message):
    print(f"ALERT: {error_message}")
    if not ALERT_WEBHOOK_URL:
        return
    try:
        payload = {
            "embeds": [
                {
                    "title": "Calendar Bot Sync Failed",
                    "description": f"```{error_message[:1800]}```",
                    "color": 15158332,
                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                }
            ]
        }
        requests.post(ALERT_WEBHOOK_URL, json=payload, timeout=15)
    except Exception as alert_err:
        print(f"Failed to send alert webhook: {alert_err}")


def get_events(now):
    if not CREDS_JSON:
        raise ValueError("Missing GOOGLE_CREDS_JSON environment variable.")

    tz = get_local_tz()
    creds = service_account.Credentials.from_service_account_info(
        json.loads(CREDS_JSON),
        scopes=["https://www.googleapis.com/auth/calendar.readonly"],
    )
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)

    _, last_day = calendar.monthrange(now.year, now.month)
    start_local = datetime.datetime(now.year, now.month, 1, 0, 0, 0, tzinfo=tz)
    end_local = datetime.datetime(now.year, now.month, last_day, 23, 59, 59, tzinfo=tz)

    start_utc = start_local.astimezone(datetime.timezone.utc).isoformat()
    end_utc = end_local.astimezone(datetime.timezone.utc).isoformat()

    events = []
    page_token = None
    while True:
        res = (
            service.events()
            .list(
                calendarId=CALENDAR_ID,
                timeMin=start_utc,
                timeMax=end_utc,
                timeZone=TIMEZONE_NAME,
                singleEvents=True,
                orderBy="startTime",
                pageToken=page_token,
            )
            .execute()
        )
        events.extend(res.get("items", []))
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return events


def parse_event_start_local(ev):
    start_obj = ev.get("start", {})
    start_str = start_obj.get("dateTime") or start_obj.get("date")
    if not start_str:
        return None, False
    if "T" in start_str:
        dt_local = datetime.datetime.fromisoformat(start_str.replace("Z", "+00:00")).astimezone(get_local_tz())
        return dt_local, True
    dt_date = datetime.datetime.strptime(start_str[:10], "%Y-%m-%d").replace(tzinfo=get_local_tz())
    return dt_date, False


def format_time(time_str):
    if not time_str or "T" not in time_str:
        return ""
    dt = datetime.datetime.fromisoformat(time_str.replace("Z", "+00:00"))
    dt_local = dt.astimezone(get_local_tz())
    return dt_local.strftime("%I:%M%p").replace(":00", "").lstrip("0").lower()


def classify_event(ev):
    summary = (ev.get("summary") or "").strip()
    upper = summary.upper()

    if "NO STREAM" in upper:
        return {
            "category": "no_stream",
            "color": GREY_DIM_COLOR,
            "badge": "",
            "is_dim": True,
        }
    if "SQUISHMAS" in upper or "WATCH PARTY" in upper or "MOVIE MARATHON" in upper or "DISCORD" in upper:
        return {
            "category": "discord",
            "color": DISCORD_EVENT_COLOR,
            "badge": "[DC] ",
            "is_dim": False,
        }
    if "JB STREAM" in upper or upper.startswith("JB ") or "JELLYBEAN" in upper:
        return {
            "category": "jb_stream",
            "color": JB_STREAM_COLOR,
            "badge": "[JB] ",
            "is_dim": False,
        }
    return {
        "category": "stream",
        "color": NEON_PURPLE_GLOW,
        "badge": "",
        "is_dim": False,
    }


def wrap_text(text, font, max_width):
    lines = []
    words = text.split()
    while words:
        line = ""
        while words:
            test_line = f"{line}{words[0]} "
            try:
                w = font.getlength(test_line.strip())
            except AttributeError:
                w = font.getsize(test_line.strip())[0]
            if w <= max_width:
                line += f"{words.pop(0)} "
            else:
                break
        if not line:
            line = words.pop(0)
        lines.append(line.strip())
    return lines


def draw_heavy_neon_bloom(draw, coords, color, intensity=16):
    for i in range(intensity, 0, -1):
        alpha = max(5, min(255, int(180 * (1 / (i ** 1.3)))))
        glow_color = (*color[:3], alpha)
        draw.rounded_rectangle(
            [coords[0] - i, coords[1] - i, coords[2] + i, coords[3] + i],
            radius=15,
            outline=glow_color,
            width=i,
        )
    draw.rounded_rectangle(coords, radius=15, outline=(255, 255, 255, 255), width=2)
    draw.rounded_rectangle(coords, radius=15, outline=(*color[:3], 255), width=4)


def find_best_blank_span(month_cal, box_w, box_h, margin_x, margin_y):
    candidates = []
    for row_idx in (0, len(month_cal) - 1):
        row = month_cal[row_idx]
        run_start = None
        for col_idx, day in enumerate(row):
            if day == 0 and run_start is None:
                run_start = col_idx
            elif day != 0 and run_start is not None:
                candidates.append((row_idx, run_start, col_idx - 1))
                run_start = None
        if run_start is not None:
            candidates.append((row_idx, run_start, len(row) - 1))

    if not candidates:
        return None

    best_row, start_c, end_c = max(candidates, key=lambda item: item[2] - item[1])
    x_start = margin_x + start_c * box_w + 14
    x_end = margin_x + (end_c + 1) * box_w - 14
    y_start = margin_y + best_row * box_h + 10
    y_end = margin_y + (best_row + 1) * box_h - 10
    return x_start, y_start, x_end, y_end


def draw_month_title(draw, title_text, font_path, month_cal, box_w, box_h, margin_x, margin_y):
    span = find_best_blank_span(month_cal, box_w, box_h, margin_x, margin_y)
    if span:
        x_start, y_start, x_end, y_end = span
        max_w = max(80, x_end - x_start)
        max_h = max(40, y_end - y_start)
        cx = (x_start + x_end) // 2
        cy = (y_start + y_end) // 2
    else:
        max_w = 600
        max_h = 120
        cx = 1920 // 2
        cy = 1080 // 2

    font_size = min(140, max_h)
    while font_size > 24:
        font = ImageFont.truetype(font_path, font_size)
        bbox = draw.textbbox((0, 0), title_text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        if tw <= max_w and th <= max_h:
            break
        font_size -= 4

    font = ImageFont.truetype(font_path, font_size)
    draw.text((cx + 3, cy + 3), title_text, font=font, fill=(0, 0, 0, 210), anchor="mm")
    draw.text((cx, cy), title_text, font=font, fill=ACCENT_GOLD_GLOW, anchor="mm")


def draw_centered_events(draw, coords, events, font_path, box_w, gap, force_grey=False):
    base_font_size = 24
    styled_items = []

    for ev in events:
        meta = classify_event(ev)
        t_str = format_time(ev.get("start", {}).get("dateTime"))
        raw_summary = (ev.get("summary") or "(No Title)").strip()
        is_dim = force_grey or meta["is_dim"]
        display_summary = f"{meta['badge']}{raw_summary}"
        if is_dim:
            display_summary = display_summary.upper()
        line_text = f"{t_str} | {display_summary}" if t_str else display_summary
        line_color = GREY_DIM_COLOR if is_dim else meta["color"]
        styled_items.append((line_text, line_color, is_dim))

    current_size = base_font_size

    def get_layout(f_size):
        f = ImageFont.truetype(font_path, f_size)
        lh = int(f_size * 1.35)
        wrapped_rows = []
        for text_val, col_val, dim_val in styled_items:
            for chunk in wrap_text(text_val, f, max(60, (box_w - gap) - 32)):
                wrapped_rows.append((chunk, col_val, dim_val))
        return wrapped_rows, lh

    chunks, lh = get_layout(current_size)
    available_h = max(20, (coords[3] - coords[1]) - 68)

    while len(chunks) * lh > available_h and current_size > 12:
        current_size -= 1
        chunks, lh = get_layout(current_size)

    if not chunks:
        return

    final_font = ImageFont.truetype(font_path, current_size)
    total_text_h = len(chunks) * lh
    start_y = coords[1] + 58 + max(0, (available_h - total_text_h) // 2)
    center_x = coords[0] + (box_w - gap) // 2

    curr_y = start_y
    for chunk, col_val, dim_val in chunks:
        tw = final_font.getlength(chunk)
        bg_alpha = 75 if dim_val else 135
        text_alpha = 145 if dim_val else 255
        draw.rounded_rectangle(
            [
                center_x - tw // 2 - 8,
                curr_y - (lh // 2) + 2,
                center_x + tw // 2 + 8,
                curr_y + (lh // 2) - 2,
            ],
            radius=6,
            fill=(0, 0, 0, bg_alpha),
        )
        draw.text(
            (center_x, curr_y),
            chunk,
            font=final_font,
            fill=(col_val[0], col_val[1], col_val[2], text_alpha),
            anchor="mm",
        )
        curr_y += lh


def build_background():
    if os.path.exists(BG_PATH):
        bg = Image.open(BG_PATH).convert("RGBA").resize((1920, 1080), Image.Resampling.LANCZOS)
        overlay = Image.new("RGBA", (1920, 1080), (10, 2, 20, 125))
        return Image.alpha_composite(bg, overlay)

    img = Image.new("RGBA", (1920, 1080), BRAND_PURPLE_DARK)
    draw = ImageDraw.Draw(img)
    midnight_edges = (5, 0, 15, 255)
    max_diag = math.sqrt(960**2 + 540**2)
    for y in range(0, 1080, 4):
        dy = (540 - y) ** 2
        for x in range(1920):
            dist = math.sqrt((960 - x) ** 2 + dy)
            ratio = min(dist / max_diag, 1.0)
            r = int(BRAND_PURPLE_LIGHT[0] * (1 - ratio) + midnight_edges[0] * ratio)
            g = int(BRAND_PURPLE_LIGHT[1] * (1 - ratio) + midnight_edges[1] * ratio)
            b = int(BRAND_PURPLE_LIGHT[2] * (1 - ratio) + midnight_edges[2] * ratio)
            draw.point((x, y), fill=(r, g, b, 230))
    return img


def get_day_box_accent(day_events):
    """Picks the primary border accent for a day box based on its active events."""
    active_metas = [classify_event(ev) for ev in day_events if not classify_event(ev)["is_dim"]]
    if not active_metas:
        return None
    for target in ("discord", "jb_stream", "stream"):
        for m in active_metas:
            if m["category"] == target:
                return m["color"]
    return NEON_PURPLE_GLOW


def create_image(events, now):
    img = build_background()
    draw = ImageDraw.Draw(img)

    global_margin = 25
    box_w = (1920 - (2 * global_margin)) // 7
    month_cal = calendar.monthcalendar(now.year, now.month)
    num_rows = len(month_cal)
    box_h = (1080 - (2 * global_margin)) // num_rows
    gap = 12

    title_font_path = "ariblk.ttf" if os.path.exists("ariblk.ttf") else "arial.ttf"
    font_path = "arial.ttf"
    num_f = ImageFont.truetype(font_path, 30)

    _, last_day = calendar.monthrange(now.year, now.month)
    event_map = {d: [] for d in range(1, last_day + 1)}

    for ev in events:
        dt_local, _ = parse_event_start_local(ev)
        if not dt_local:
            continue
        if dt_local.year == now.year and dt_local.month == now.month and dt_local.day in event_map:
            event_map[dt_local.day].append(ev)

    today_coords = None
    for r, week in enumerate(month_cal):
        for c, day in enumerate(week):
            if day == 0:
                continue
            coords = [
                global_margin + c * box_w,
                global_margin + r * box_h,
                global_margin + c * box_w + box_w - gap,
                global_margin + r * box_h + box_h - gap,
            ]

            day_events = event_map.get(day, [])
            accent = get_day_box_accent(day_events)

            if day == now.day:
                today_coords = coords
                continue

            if accent is None:
                draw.rounded_rectangle(
                    coords,
                    radius=15,
                    outline=(100, 100, 120, 70),
                    width=2,
                    fill=(20, 20, 30, 165),
                )
                draw.text((coords[0] + 18, coords[1] + 16), str(day), font=num_f, fill=(255, 255, 255, 85))
                if day_events:
                    draw_centered_events(draw, coords, day_events, font_path, box_w, gap, force_grey=True)
            else:
                draw_heavy_neon_bloom(draw, coords, accent, intensity=10)
                draw.rounded_rectangle(coords, radius=15, fill=(15, 5, 25, 205))
                draw.text((coords[0] + 18, coords[1] + 16), str(day), font=num_f, fill=(255, 255, 255, 160))
                draw_centered_events(draw, coords, day_events, font_path, box_w, gap)

    if today_coords:
        draw_heavy_neon_bloom(draw, today_coords, ACCENT_GOLD_GLOW, intensity=20)
        draw.rounded_rectangle(today_coords, radius=15, fill=(50, 30, 10, 235))
        draw.text(
            (today_coords[0] + 18, today_coords[1] + 16),
            str(now.day),
            font=num_f,
            fill=(255, 255, 255, 255),
        )
        draw_centered_events(draw, today_coords, event_map.get(now.day, []), font_path, box_w, gap)

    title_text = now.strftime("%B %Y").upper()
    draw_month_title(draw, title_text, title_font_path, month_cal, box_w, box_h, global_margin, global_margin)

    img.convert("RGB").save(SAVE_PATH)


def build_embed_summary(events, now):
    upcoming_lines = []
    for ev in events:
        meta = classify_event(ev)
        if meta["is_dim"]:
            continue
        dt_local, has_time = parse_event_start_local(ev)
        if not dt_local:
            continue
        if dt_local >= now - datetime.timedelta(hours=2):
            summary = (ev.get("summary") or "(No Title)").strip()
            date_label = dt_local.strftime("%a %b %d")
            time_label = f" @ {format_time(ev.get('start', {}).get('dateTime'))}" if has_time else ""
            loc_tag = " *(Discord)*" if meta["category"] == "discord" else (" *(JB)*" if meta["category"] == "jb_stream" else "")
            upcoming_lines.append(f"• **{date_label}{time_label}** — {summary}{loc_tag}")
        if len(upcoming_lines) >= 4:
            break

    header = "**Upcoming Schedule:**\n" + ("\n".join(upcoming_lines) if upcoming_lines else "• No upcoming streams or watch parties scheduled.")
    legend = "\n\n🟪 Stream  •  🟦 Discord Event (`[DC]`)  •  🩷 JB Stream (`[JB]`)  •  🟨 Today"
    synced = f"\n*Last synced: {now.strftime('%b %d, %Y at %I:%M %p %Z')}*"
    return f"{header}{legend}{synced}"


def post_to_discord(events, now):
    if not WEBHOOK_URL:
        print("No DISCORD_WEBHOOK_URL set; skipping Discord post.")
        return

    old_id = None
    if os.path.exists(ID_FILE):
        with open(ID_FILE, "r", encoding="utf-8") as f:
            old_id = f.read().strip()

    if not os.path.exists(SAVE_PATH):
        raise FileNotFoundError(f"Generated image {SAVE_PATH} not found.")

    description = build_embed_summary(events, now)
    embed_obj = {
        "title": f"{now.strftime('%B %Y')} Community & Stream Calendar",
        "description": description,
        "image": {"url": "attachment://calendar.png"},
        "color": 11810559,
    }

    patch_payload = {
        "embeds": [embed_obj],
        "attachments": [],
    }
    post_payload = {
        "embeds": [embed_obj],
    }

    with open(SAVE_PATH, "rb") as f:
        if old_id and old_id.lower() != "none":
            try:
                f.seek(0)
                res = requests.patch(
                    f"{WEBHOOK_URL}/messages/{old_id}?wait=true",
                    data={"payload_json": json.dumps(patch_payload)},
                    files={"file": ("calendar.png", f, "image/png")},
                    timeout=30,
                )
                if res.status_code in (200, 204):
                    print(f"SILENT UPDATE SUCCESS: Updated message {old_id}")
                    return
                print(f"Silent update failed (Status {res.status_code}). Creating new message.")
            except Exception as exc:
                print(f"Error during patch update: {exc}")

        f.seek(0)
        res = requests.post(
            f"{WEBHOOK_URL}?wait=true",
            data={"payload_json": json.dumps(post_payload)},
            files={"file": ("calendar.png", f, "image/png")},
            timeout=30,
        )
        if res.status_code in (200, 201, 204) and res.content:
            new_id = res.json().get("id")
            if new_id:
                with open(ID_FILE, "w", encoding="utf-8") as id_f:
                    id_f.write(str(new_id))
                print(f"NEW MESSAGE CREATED & ID SAVED: {new_id}")
        else:
            raise RuntimeError(f"Discord post failed (Status {res.status_code}): {res.text}")


def main():
    try:
        now_local = get_local_now()
        calendar_events = get_events(now_local)
        create_image(calendar_events, now_local)
        post_to_discord(calendar_events, now_local)
    except Exception as exc:
        send_failure_alert(str(exc))
        raise


if __name__ == "__main__":
    main()
