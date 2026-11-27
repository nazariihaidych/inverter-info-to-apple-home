"""Power-flow diagram renderer (pure Pillow).

Ported verbatim from the standalone ``app.py``; only the data source changed.
The original fetched sensor values over HA's WebSocket/REST API and served the
frame as MJPEG. Here the Home Assistant integration passes the values in and
this module just draws the frame — no network, no threads, no HTTP server.
"""
import io
import math
import os
import time
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

# ---- assets (bundled next to this module) -------------------------------
_HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(_HERE, "fonts")
ICON_DIR = os.path.join(_HERE, "icons")


def _font(name, size):
    """Load a bundled DejaVu face; fall back to Pillow's default if missing so
    the integration never hard-fails over a font."""
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


F_TITLE = _font("DejaVuSans-Bold.ttf", 34)
F_LBL = _font("DejaVuSans-Bold.ttf", 32)
F_VAL = _font("DejaVuSans-Bold.ttf", 52)
F_SM = _font("DejaVuSans.ttf", 23)
F_SMB = _font("DejaVuSans-Bold.ttf", 23)   # status lines (bold)

W, H = 1280, 720
# iOS dark-mode system palette
BG, CARD, TRACK = "#000000", "#1c1c1e", "#3a3a3c"
TXT, SUB, RED = "#ffffff", "#8e8e93", "#ff453a"
RING, LIVE = "#48484a", "#30d158"
ORANGE, YELLOW = "#ff9f0a", "#ffd60a"   # voltage-range pill colours
C = {"pv": "#ffd60a", "batt": "#30d158", "grid": "#0a84ff", "load": "#bf5af2"}
GLOW = {"pv": "#5a4e10", "batt": "#145229", "grid": "#0b3a66", "load": "#452063"}
INV = (640, 360)
POS = {"pv": (640, 120), "grid": (194, 360), "load": (1086, 360), "batt": (640, 600)}
NW, NH = 340, 168
# flow line is trimmed by this many px on the node side (clears the icon/text stack);
# the hub side is trimmed by the hub radius.
NODE_PAD = {"pv": 68, "batt": 82, "grid": 180, "load": 180}
HUB_PAD = 66

DOT_SPACING = 55          # target px between flow comets (same gap on every line)
DOT_SPEED = 30            # comet travel speed in px/sec (same on every line length)
PILL_DX = 72              # horizontal offset of the hub status/temperature pills

# Node/title labels, overridable per config entry (see camera / config flow).
DEFAULT_LABELS = {"title": "Power Flow", "pv": "Solar", "grid": "Grid",
                  "load": "Home", "batt": "Battery"}

ICON_PX = 66              # battery + fallback size
BIG_ICON_PX = 78          # solar / grid / home — a touch larger
HUB_PX = 92
ICON_PX_BY_KEY = {"pv": BIG_ICON_PX, "grid": BIG_ICON_PX, "load": BIG_ICON_PX, "batt": ICON_PX}


def _load_icon(name, px=ICON_PX):
    """Load a rasterized icon at px size. Returns None (frame falls back to
    text-only) if the file is missing."""
    try:
        im = Image.open(os.path.join(ICON_DIR, f"{name}.png")).convert("RGBA")
    except Exception:  # noqa: BLE001 - a missing icon must never break a frame
        return None
    return im.resize((px, px), Image.LANCZOS)


ICONS = {"pv": _load_icon("solar", ICON_PX_BY_KEY["pv"]),
         "grid": _load_icon("grid", ICON_PX_BY_KEY["grid"]),
         "load": _load_icon("home", ICON_PX_BY_KEY["load"]),
         "batt": _load_icon("battery", ICON_PX_BY_KEY["batt"])}
HUB_ICON = _load_icon("inverter", HUB_PX)


def pw(w):
    a = abs(w)
    return f"{a:.0f} W" if a < 1000 else f"{a / 1000:.1f} kW"


def pe(kwh):
    return f"{kwh:.1f} kWh"


def numf(x):
    """Parse a raw HA state to float, or None if missing/non-numeric."""
    try:
        return float(str(x).strip())
    except (TypeError, ValueError):
        return None


def volt_color(v):
    """Pill colour by AC voltage band (worst first)."""
    if v < 10 or v > 245:
        return RED
    if v < 200 or v > 235:
        return ORANGE
    if v < 218 or v > 225:
        return YELLOW
    return LIVE                              # 218–225 = nominal


def volt_pill(d, cx, cy, text, color):
    """Draw a coloured pill with centred text; returns its width."""
    pf = F_SMB.font_variant(size=15)
    pw2, ph = d.textlength(text, font=pf) + 16, 24
    d.rounded_rectangle((cx - pw2 / 2, cy - ph / 2, cx + pw2 / 2, cy + ph / 2), ph / 2, fill=color)
    d.text((cx, cy), text, font=pf, fill=(TXT if color == RED else BG), anchor="mm")
    return pw2


def temp_color(t):
    """Pill colour by temperature band."""
    if t >= 80:
        return RED
    if t >= 65:
        return ORANGE
    if t >= 50:
        return YELLOW
    return LIVE


def corner_pill(d, cx, cy, text, color):
    """Status-style pill (with a thin gap border) centred on (cx, cy)."""
    pf = F_SMB.font_variant(size=16)
    pw_, ph = d.textlength(text, font=pf) + 22, 26
    d.rounded_rectangle((cx - pw_ / 2 - 2, cy - ph / 2 - 2, cx + pw_ / 2 + 2, cy + ph / 2 + 2),
                        (ph + 4) / 2, fill=BG)      # thin gap border off the hub ring
    d.rounded_rectangle((cx - pw_ / 2, cy - ph / 2, cx + pw_ / 2, cy + ph / 2), ph / 2, fill=color)
    d.text((cx, cy), text, font=pf, fill=(TXT if color == RED else BG), anchor="mm")


def fault_active(s):
    """True when the inverter fault sensor reports an actual fault."""
    return bool(s) and str(s).strip().lower() not in (
        "0", "0.0", "", "no fault", "none", "unknown", "unavailable", "ok", "normal")


PAD = 20  # inner horizontal padding of a card


def fit(d, text, font, maxw, floor=15):
    """Return font (shrunk if needed) so `text` fits within maxw px."""
    while font.size > floor and d.textlength(text, font=font) > maxw:
        font = font.font_variant(size=font.size - 1)
    return font


def _trim(a, b, pad_a, pad_b):
    """Shorten the segment a->b by pad_a at the a end and pad_b at the b end."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    return (a[0] + ux * pad_a, a[1] + uy * pad_a), (b[0] - ux * pad_b, b[1] - uy * pad_b)


def node(d, img, key, label, value, sub=None, sub2=None, sub_fill=SUB, sub_font=F_SM,
         sub_pill=None, mid_pill=None, soc=None):
    x, y = POS[key]
    maxw = NW - 2 * PAD
    # order: name -> icon -> power -> [pill] -> status (accent) -> total (dim grey)
    d.text((x, y - 87), label, font=F_LBL, fill=C[key], anchor="mm")
    icon = ICONS.get(key)
    if icon is not None:
        iw, ih = icon.size
        img.paste(icon, (int(x - iw / 2), int(y - 31 - ih / 2)), icon)
    d.text((x, y + 34), value, font=fit(d, value, F_VAL, maxw), fill=TXT, anchor="mm")
    sub_y = 76
    if mid_pill:                               # coloured pill centred under the power value
        volt_pill(d, x, y + 70, mid_pill[0], mid_pill[1])
        sub_y = 104
    if sub:
        sf = fit(d, sub, sub_font, maxw)
        if sub_pill:                           # status text + a coloured pill to its right
            tw = d.textlength(sub, font=sf)
            pw2 = d.textlength(sub_pill[0], font=F_SMB.font_variant(size=15)) + 16
            gap = 10
            sx = x - (tw + gap + pw2) / 2      # centre the status+pill group
            d.text((sx, y + sub_y), sub, font=sf, fill=sub_fill, anchor="lm")
            volt_pill(d, sx + tw + gap + pw2 / 2, y + sub_y, sub_pill[0], sub_pill[1])
        else:
            d.text((x, y + sub_y), sub, font=sf, fill=sub_fill, anchor="mm")
    if sub2:
        d.text((x, y + sub_y + 24), sub2, font=fit(d, sub2, F_SM, maxw), fill=SUB, anchor="mm")
    if soc is not None:
        bw, yb = 190, y + 118
        x0, x1 = x - bw / 2, x + bw / 2
        d.rounded_rectangle((x0, yb - 6, x1, yb), 3, fill=TRACK)
        fw = bw * max(0, min(soc, 100)) / 100
        if fw >= 6:
            d.rounded_rectangle((x0, yb - 6, x0 + fw, yb), 3, fill=C[key])


def node_h(d, img, key, name, value, sub=None, soc=None, sub_fill=SUB, sub_font=F_SM):
    """Horizontal header: icon left, name + power stacked right, so the vertical
    flow line gets more length; sub line (and optional SOC bar) sit below."""
    x, y = POS[key]
    cy = y - 25                              # header centre
    icon = ICONS.get(key)
    iw, ih = icon.size if icon is not None else (ICON_PX, ICON_PX)
    vf = fit(d, value, F_VAL, 300)
    block = max(d.textlength(value, font=vf), d.textlength(name, font=F_LBL))
    left = x - (iw + 20 + block) / 2         # centre the icon+text cluster on x
    if icon is not None:
        img.paste(icon, (int(left), int(cy - ih / 2)), icon)
    tx = left + iw + 20
    d.text((tx, cy - 19), name, font=F_LBL, fill=C[key], anchor="lm")
    d.text((tx, cy + 19), value, font=vf, fill=TXT, anchor="lm")
    if sub:
        d.text((x, y + 36), sub, font=fit(d, sub, sub_font, NW - 2 * PAD), fill=sub_fill, anchor="mm")
    if soc is not None:
        bw, yb = 190, y + 62
        x0, x1 = x - bw / 2, x + bw / 2
        d.rounded_rectangle((x0, yb - 6, x1, yb), 3, fill=TRACK)
        fw = bw * max(0, min(soc, 100)) / 100
        if fw >= 6:
            d.rounded_rectangle((x0, yb - 6, x0 + fw, yb), 3, fill=C[key])


def parse_dt(s):
    try:
        return datetime.fromisoformat(str(s).strip())
    except (TypeError, ValueError):
        return None


def hm(dt):
    return dt.astimezone().strftime("%H:%M")


def outage_panel(d, ex):
    """Compact power-outage schedule panel above the Grid node (if data exists):
    when power will go off / come back, plus the next outage time and duration."""
    state = str(ex.get("outage_state") or "").strip().lower()
    if state in ("", "unavailable", "unknown", "none"):
        return
    off_dt, on_dt = parse_dt(ex.get("outage_off")), parse_dt(ex.get("outage_on"))
    is_out = state in ("planned_outage", "emergency", "outage")
    if not is_out and off_dt is None:
        return                               # power on and nothing scheduled -> hide panel
    sc = RED if state == "emergency" else ORANGE if is_out else LIVE
    label = {"normal": "Power on", "planned_outage": "Planned outage",
             "emergency": "Emergency outage"}.get(state, state.replace("_", " ").title())
    cx, maxw = POS["grid"][0], NW - 2 * PAD
    # primary line (what the user wants first) + secondary (next outage / duration)
    if is_out:
        l2 = f"Back at {hm(on_dt)}" if on_dt else "Reconnection unknown"
        l3 = f"Next {hm(off_dt)}" if (off_dt and (not on_dt or off_dt > on_dt)) else None
    else:
        l2 = f"Off at {hm(off_dt)}" if off_dt else "No outage scheduled"
        dur = (on_dt - off_dt).total_seconds() / 3600 if (off_dt and on_dt and on_dt > off_dt) else None
        l3 = f"Duration {dur:g} h" if dur else None
    lf = fit(d, label, F_SMB.font_variant(size=19), maxw - 24)
    f2 = fit(d, l2, F_SM, maxw)
    f3 = fit(d, l3, F_SM, maxw) if l3 else None
    # border sized to the widest line (status dot+label, l2, l3)
    content = max(20 + d.textlength(label, font=lf), d.textlength(l2, font=f2),
                  d.textlength(l3, font=f3) if l3 else 0)
    bw = min(NW, content + 44)
    top = 500                                # below the Grid node
    by1 = top + (96 if l3 else 70)
    d.rounded_rectangle((cx - bw / 2, top, cx + bw / 2, by1), 16, outline=sc, width=2)
    # status: colour dot + label, centred as a group
    tw = d.textlength(label, font=lf)
    gx = cx - (20 + tw) / 2
    d.ellipse((gx, top + 18, gx + 12, top + 30), fill=sc)
    d.text((gx + 20, top + 24), label, font=lf, fill=sc, anchor="lm")
    d.text((cx, top + 52), l2, font=f2, fill=TXT, anchor="mm")
    if l3:
        d.text((cx, top + 78), l3, font=f3, fill=SUB, anchor="mm")


def render(v, ex, ts, stale, labels=None):
    """Draw one frame and return JPEG bytes.

    v     -- {"pv","batt","grid","load","soc"} in watts / percent (inversions
             already applied by the caller).
    ex    -- extras snapshot (raw HA state strings keyed by role; see const.EXTRA_KEYS).
    ts    -- epoch seconds of the most recent value update (0 if never).
    stale -- True when the data is considered stale (drives the "NO DATA" state).
    labels -- optional {"title","pv","grid","load","batt"} display-name overrides.
    """
    lbl = {**DEFAULT_LABELS, **(labels or {})}
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    pv, batt, grid, load = (v.get(k, 0.0) for k in ("pv", "batt", "grid", "load"))
    soc = v.get("soc", 0.0)

    # key -> (watts, flows toward inverter?)
    flows = {"pv": (pv, True), "batt": (batt, batt > 0), "grid": (grid, grid > 0), "load": (load, False)}
    now = time.time()
    for k, (w, inward) in flows.items():
        active = abs(w) >= 20 and not stale
        # trim both ends so the line floats between the node's icon/text and the hub
        p_node, p_hub = _trim(POS[k], INV, NODE_PAD[k], HUB_PAD)
        d.line([p_node, p_hub], fill=C[k] if active else CARD, width=3)
        if active:
            # comets: a bright head travels toward the destination so direction is clear
            (x0, y0), (x1, y1) = (p_node, p_hub) if inward else (p_hub, p_node)
            dx, dy = x1 - x0, y1 - y0
            seg = math.hypot(dx, dy) or 1.0
            ndots = max(1, round(seg / DOT_SPACING))   # constant gap on every line length
            phase = (now * DOT_SPEED / seg) % 1.0      # constant px/sec regardless of length
            r, glow = 8, 5                             # white head + glow halo (no trail)
            for c in range(ndots):
                t = (phase + c / ndots) % 1
                x, y = x0 + dx * t, y0 + dy * t
                d.ellipse((x - r - glow, y - r - glow, x + r + glow, y + r + glow), fill=GLOW[k])
                d.ellipse((x - r, y - r, x + r, y + r), fill=TXT)

    faulted = fault_active(ex.get("inv_fault"))
    d.ellipse((INV[0] - 62, INV[1] - 62, INV[0] + 62, INV[1] + 62), fill=CARD,
              outline=RED if faulted else RING, width=3 if faulted else 2)
    if HUB_ICON is not None:
        img.paste(HUB_ICON, (int(INV[0] - HUB_PX / 2), int(INV[1] - HUB_PX / 2)), HUB_ICON)
    hubw = 480            # open space between the Grid/Home nodes
    # health pill at the hub top-right: red fault / grey stale / green ok
    sc = RED if faulted else RING if stale else LIVE
    st = str(ex.get("inv_state") or "").strip()
    if not st or st.lower() in ("unavailable", "unknown", "none"):
        st = "No data" if stale else ("Fault" if faulted else "OK")
    corner_pill(d, INV[0] + PILL_DX, INV[1] - 54, st, sc)
    # inverter temperature pill, same horizontal spot as the status pill (hub right)
    inv_temp = numf(ex.get("inv_temp"))
    if inv_temp is not None:
        corner_pill(d, INV[0] + PILL_DX, INV[1] + 54, f"{inv_temp:.0f}°C", temp_color(inv_temp))
    if faulted:
        label = f"Fault: {str(ex.get('inv_fault')).strip()}"
        pf = fit(d, label, F_SM, hubw - 24)
        tw, py = d.textlength(label, font=pf), INV[1] + 113
        d.rounded_rectangle((INV[0] - tw / 2 - 12, py - 15, INV[0] + tw / 2 + 12, py + 15),
                            15, fill="#3a0f0f", outline=RED, width=1)
        d.text((INV[0], py), label, font=pf, fill=RED, anchor="mm")

    d.text((48, 44), lbl["title"], font=F_TITLE, fill=TXT, anchor="lm")

    # Solar: horizontal header + today's yield (a total -> dim grey)
    pv_today = numf(ex.get("pv_today"))
    node_h(d, img, "pv", lbl["pv"], pw(pv),
           f"Today {pe(pv_today)}" if pv_today is not None else None)

    # Grid: status (accent/red, bold) + voltage pill, and today's energy with a
    # direction arrow (-> importing / <- exporting)
    gstatus = "Importing" if grid > 20 else "Exporting" if grid < -20 else "Idle"
    grid_off = ex.get("grid_on") == "off"
    imp_today = numf(ex.get("import_today"))
    arrow = "←" if grid < -20 else "→"          # <- export / -> import
    grid_total = f"{arrow} Today {pe(imp_today)}" if imp_today is not None else None
    grid_v = numf(ex.get("grid_v"))
    gpill = (f"{grid_v:.0f} V", volt_color(grid_v)) if grid_v is not None else None
    node(d, img, "grid", lbl["grid"], pw(grid),
         "Offline" if grid_off else gstatus, grid_total,
         sub_fill=RED if grid_off else C["grid"], sub_font=F_SMB, sub_pill=gpill)

    # Home: voltage pill under the power value + today's consumption
    load_today = numf(ex.get("load_today"))
    load_v = numf(ex.get("load_v"))
    hpill = (f"{load_v:.0f} V", volt_color(load_v)) if load_v is not None else None
    node(d, img, "load", lbl["load"], pw(load),
         f"Today {pe(load_today)}" if load_today is not None else None, mid_pill=hpill)

    # Battery: status line (SOC % · state · temp, accent + bold) plus SOC bar
    bstate = "Discharging" if batt > 20 else "Charging" if batt < -20 else "Idle"
    batt_temp = numf(ex.get("batt_temp"))
    bsub = f"{soc:.0f}%  ·  {bstate}" + (f"  ·  {batt_temp:.0f}°C" if batt_temp is not None else "")
    node_h(d, img, "batt", lbl["batt"], pw(batt), bsub, soc=soc,
           sub_fill=C["batt"], sub_font=F_SMB)

    outage_panel(d, ex)                      # power-outage schedule above Grid (if configured)

    # freshness (top-right): colored dot + text
    dot = RED if stale else LIVE
    txt = "NO DATA" if stale else "Updated " + time.strftime("%H:%M:%S", time.localtime(ts))
    sy = 44
    d.text((W - 24, sy), txt, font=F_SM, fill=RED if stale else SUB, anchor="rm")
    tw = d.textlength(txt, font=F_SM)
    d.ellipse((W - 24 - tw - 20, sy - 6, W - 24 - tw - 8, sy + 6), fill=dot)

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()
