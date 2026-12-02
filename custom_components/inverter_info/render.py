"""Power-flow diagram renderer (pure Pillow).

Originally ported verbatim from the standalone ``app.py``. It now supports three
selectable layouts (``simple`` / ``standard`` / ``zones``), an optional
generator node, and English/Ukrainian on-diagram text — all passed in by the
Home Assistant camera; this module just draws the frame (no network, no threads).
"""
import io
import math
import os
import time
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFont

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
C = {"pv": "#ffd60a", "batt": "#30d158", "grid": "#0a84ff", "load": "#bf5af2",
     "gen": "#ff9f0a"}
GLOW = {"pv": "#5a4e10", "batt": "#145229", "grid": "#0b3a66", "load": "#452063",
        "gen": "#5a3a0a"}
INV = (640, 360)
POS = {"pv": (640, 120), "grid": (194, 360), "load": (1086, 360), "batt": (640, 600)}
POS_GEN = (892, 556)        # compact generator node (standard theme) lower-right quadrant
POS_GEN_SIMPLE = (936, 566)  # generator card (simple theme) — clears the Battery card
NW, NH = 340, 168
# flow line is trimmed by this many px on the node side (clears the icon/text stack);
# the hub side is trimmed by the hub radius.
NODE_PAD = {"pv": 68, "batt": 82, "grid": 180, "load": 180}
HUB_PAD = 66

DOT_SPACING = 55          # target px between flow comets (same gap on every line)
DOT_SPEED = 30            # comet travel speed in px/sec (same on every line length)
PILL_DX = 72              # horizontal offset of the hub status/temperature pills

# ---- localisation --------------------------------------------------------
# Every string drawn onto the diagram; node labels live in DEFAULT_LABELS_BY_LANG.
STRINGS = {
    "en": {
        "importing": "Importing", "exporting": "Exporting", "idle": "Idle",
        "offline": "Offline", "discharging": "Discharging", "charging": "Charging",
        "today": "Today", "updated": "Updated", "nodata": "NO DATA",
        "st_ok": "OK", "st_fault": "Fault", "st_nodata": "No data", "fault": "Fault",
        "power_on": "Power on", "planned_outage": "Planned outage",
        "emergency_outage": "Emergency outage", "back_at": "Back at {t}",
        "reconnection_unknown": "Reconnection unknown", "next_at": "Next {t}",
        "off_at": "Off at {t}", "no_outage": "No outage scheduled",
        "duration": "Duration {d} h",
    },
    "uk": {
        "importing": "Імпорт", "exporting": "Експорт", "idle": "Очікування",
        "offline": "Офлайн", "discharging": "Розряджання", "charging": "Заряджання",
        "today": "Сьогодні", "updated": "Оновлено", "nodata": "НЕМАЄ ДАНИХ",
        "st_ok": "Норма", "st_fault": "Збій", "st_nodata": "Немає даних", "fault": "Збій",
        "power_on": "Живлення є", "planned_outage": "Планове відключення",
        "emergency_outage": "Аварійне відключення", "back_at": "Увімкнення о {t}",
        "reconnection_unknown": "Час увімкнення невідомий", "next_at": "Наступне {t}",
        "off_at": "Вимкнення о {t}", "no_outage": "Відключень не заплановано",
        "duration": "Тривалість {d} год",
    },
}

DEFAULT_LABELS_BY_LANG = {
    "en": {"title": "Power Flow", "pv": "Solar", "grid": "Grid", "load": "Home",
           "batt": "Battery", "gen": "Generator"},
    "uk": {"title": "Потік енергії", "pv": "Сонячні", "grid": "Мережа", "load": "Дім",
           "batt": "Батарея", "gen": "Генератор"},
}
EN_LABELS = DEFAULT_LABELS_BY_LANG["en"]


def tr(lang, key, **kw):
    """Localised string for `key`; falls back to English, then the raw key."""
    table = STRINGS.get(lang, STRINGS["en"])
    s = table.get(key) or STRINGS["en"].get(key, key)
    return s.format(**kw) if kw else s


ICON_PX = 66              # battery + fallback size
BIG_ICON_PX = 78          # solar / grid / home — a touch larger
HUB_PX = 92
GEN_ICON_PX = 60          # compact generator node / zone icon
ICON_PX_BY_KEY = {"pv": BIG_ICON_PX, "grid": BIG_ICON_PX, "load": BIG_ICON_PX,
                  "batt": ICON_PX, "gen": GEN_ICON_PX}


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
         "batt": _load_icon("battery", ICON_PX_BY_KEY["batt"]),
         "gen": _load_icon("generator", ICON_PX_BY_KEY["gen"])}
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


def corner_pill(d, cx, cy, text, color, bg=BG):
    """Status-style pill (with a thin gap border) centred on (cx, cy)."""
    pf = F_SMB.font_variant(size=16)
    pw_, ph = d.textlength(text, font=pf) + 22, 26
    d.rounded_rectangle((cx - pw_ / 2 - 2, cy - ph / 2 - 2, cx + pw_ / 2 + 2, cy + ph / 2 + 2),
                        (ph + 4) / 2, fill=bg)      # thin gap border off the hub ring
    d.rounded_rectangle((cx - pw_ / 2, cy - ph / 2, cx + pw_ / 2, cy + ph / 2), ph / 2, fill=color)
    d.text((cx, cy), text, font=pf, fill=(TXT if color == RED else BG), anchor="mm")


def fault_active(s):
    """True when the inverter fault sensor reports an actual fault."""
    return bool(s) and str(s).strip().lower() not in (
        "0", "0.0", "", "no fault", "none", "unknown", "unavailable", "ok", "normal")


def gen_connected(ex):
    """True when the generator binary_sensor reports on (None if unconfigured)."""
    s = ex.get("gen_on")
    if s is None or str(s).strip().lower() in ("", "unavailable", "unknown", "none"):
        return None
    return str(s).strip().lower() in ("on", "true", "1", "1.0", "running", "connected")


def gen_present(v, ex):
    """True when the generator should be drawn: configured AND not switched off.

    If the generator binary_sensor is configured it rules — hidden when it
    reports off. Otherwise the node appears whenever any gen_* value exists."""
    conn = gen_connected(ex)
    if conn is False:
        return False                         # explicitly off -> hide entirely
    if conn is True:
        return True
    return numf(v.get("gen")) is not None or numf(ex.get("gen_v")) is not None \
        or numf(ex.get("gen_today")) is not None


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


def _hex(c):
    """'#rrggbb' (or 'r,g,b') -> (r, g, b) ints; black on anything unparseable."""
    try:
        s = str(c).strip()
        if s.startswith("#"):
            s = s[1:]
            if len(s) == 3:
                s = "".join(ch * 2 for ch in s)
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        parts = [int(float(p)) for p in s.split(",")]
        if len(parts) == 3:
            return tuple(max(0, min(255, p)) for p in parts)
    except (ValueError, IndexError):
        pass
    return (0, 0, 0)


def _lerp(a, b, t):
    """Blend two RGB tuples; t in [0, 1]."""
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


FLOW_WAVE = 70            # wavelength of a flow pulse along the border (px)
FLOW_SPEED = 34          # pulse travel speed (px/sec), same on every line


def _flow_pulse(d, src, dst, color, glow, now, width=4):
    """Flowing-pulse energy along src -> dst. A base-colour channel carries a
    travelling pulse that is a *darker shade of the same hue* (no white) — the
    inner-border concept is unchanged, only the fill animates as a wave."""
    (x0, y0), (x1, y1) = src, dst
    dx, dy = x1 - x0, y1 - y0
    seg = math.hypot(dx, dy) or 1.0
    base = _lerp(_hex(color), (0, 0, 0), 0.22)    # the lit border (base colour)
    dark = _lerp(_hex(color), (0, 0, 0), 0.78)    # darker, same hue -> the pulse crest
    d.line([src, dst], fill=base, width=width)             # base-colour channel
    step = 5
    n = max(2, int(seg / step))
    phase = (now * FLOW_SPEED) % FLOW_WAVE
    prev = (x0, y0)
    for i in range(1, n + 1):
        t = i / n
        x, y = x0 + dx * t, y0 + dy * t
        s = 0.5 + 0.5 * math.sin(2 * math.pi * ((seg * t - phase) / FLOW_WAVE))
        s = s ** 2.4                                        # sharpen crests -> reads as flow
        d.line([prev, (x, y)], fill=_lerp(base, dark, s), width=width)
        prev = (x, y)


def _comets(d, src, dst, color, glow, now, r=8, glow_r=5):
    """Constant-gap, constant-speed comets travelling src -> dst (destination)."""
    (x0, y0), (x1, y1) = src, dst
    dx, dy = x1 - x0, y1 - y0
    seg = math.hypot(dx, dy) or 1.0
    ndots = max(1, round(seg / DOT_SPACING))       # constant gap on every line length
    phase = (now * DOT_SPEED / seg) % 1.0          # constant px/sec regardless of length
    for c in range(ndots):
        t = (phase + c / ndots) % 1
        x, y = x0 + dx * t, y0 + dy * t
        d.ellipse((x - r - glow_r, y - r - glow_r, x + r + glow_r, y + r + glow_r), fill=glow)
        d.ellipse((x - r, y - r, x + r, y + r), fill=TXT)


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


def _outage_info(ex, lang):
    """Shared outage state -> (status_colour, label, line2, line3) or None if hidden."""
    state = str(ex.get("outage_state") or "").strip().lower()
    if state in ("", "unavailable", "unknown", "none"):
        return None
    off_dt, on_dt = parse_dt(ex.get("outage_off")), parse_dt(ex.get("outage_on"))
    is_out = state in ("planned_outage", "emergency", "outage")
    if not is_out and off_dt is None:
        return None                          # power on and nothing scheduled -> hide
    sc = RED if state == "emergency" else ORANGE if is_out else LIVE
    label_key = {"normal": "power_on", "planned_outage": "planned_outage",
                 "emergency": "emergency_outage"}.get(state)
    label = tr(lang, label_key) if label_key else state.replace("_", " ").title()
    if is_out:
        l2 = tr(lang, "back_at", t=hm(on_dt)) if on_dt else tr(lang, "reconnection_unknown")
        l3 = tr(lang, "next_at", t=hm(off_dt)) if (off_dt and (not on_dt or off_dt > on_dt)) else None
    else:
        l2 = tr(lang, "off_at", t=hm(off_dt)) if off_dt else tr(lang, "no_outage")
        dur = (on_dt - off_dt).total_seconds() / 3600 if (off_dt and on_dt and on_dt > off_dt) else None
        l3 = tr(lang, "duration", d=f"{dur:g}") if dur else None
    return sc, label, l2, l3


def outage_panel(d, ex, lang="en"):
    """Compact power-outage schedule panel above the Grid node (if data exists):
    when power will go off / come back, plus the next outage time and duration."""
    info = _outage_info(ex, lang)
    if info is None:
        return
    sc, label, l2, l3 = info
    cx, maxw = POS["grid"][0], NW - 2 * PAD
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


# ---- shared frame pieces -------------------------------------------------

def _hub(d, img, ex, stale, lang, cx, cy, pills=True, bg=BG):
    """Central inverter circle: ring + icon, and (optionally) the status and
    temperature pills. Returns whether a fault is active."""
    faulted = fault_active(ex.get("inv_fault"))
    d.ellipse((cx - 62, cy - 62, cx + 62, cy + 62), fill=CARD,
              outline=RED if faulted else RING, width=3 if faulted else 2)
    if HUB_ICON is not None:
        img.paste(HUB_ICON, (int(cx - HUB_PX / 2), int(cy - HUB_PX / 2)), HUB_ICON)
    if not pills:
        return faulted
    sc = RED if faulted else RING if stale else LIVE
    st = str(ex.get("inv_state") or "").strip()
    if not st or st.lower() in ("unavailable", "unknown", "none"):
        st = tr(lang, "st_nodata") if stale else (tr(lang, "st_fault") if faulted else tr(lang, "st_ok"))
    corner_pill(d, cx + PILL_DX, cy - 54, st, sc, bg=bg)
    inv_temp = numf(ex.get("inv_temp"))
    if inv_temp is not None:
        corner_pill(d, cx - 56, cy + 54, f"{inv_temp:.0f}°C", temp_color(inv_temp), bg=bg)
    return faulted


def _title(d, lbl):
    d.text((48, 44), lbl["title"], font=F_TITLE, fill=TXT, anchor="lm")


def _freshness(d, ts, stale, lang):
    """Top-right freshness indicator: coloured dot + text."""
    dot = RED if stale else LIVE
    txt = tr(lang, "nodata") if stale else tr(lang, "updated") + " " + \
        time.strftime("%H:%M:%S", time.localtime(ts))
    sy = 44
    d.text((W - 24, sy), txt, font=F_SM, fill=RED if stale else SUB, anchor="rm")
    tw = d.textlength(txt, font=F_SM)
    d.ellipse((W - 24 - tw - 20, sy - 6, W - 24 - tw - 8, sy + 6), fill=dot)


def _grid_status(grid, lang):
    return tr(lang, "importing") if grid > 20 else tr(lang, "exporting") if grid < -20 else tr(lang, "idle")


def _batt_state(batt, lang):
    return tr(lang, "discharging") if batt > 20 else tr(lang, "charging") if batt < -20 else tr(lang, "idle")


# ---- generator (standard & simple themes) --------------------------------

def _gen_node(d, img, lbl, ex, gen_w, stale, now, lang):
    """Compact generator node on a diagonal flow line in the lower-right quadrant."""
    gx, gy = POS_GEN
    active = abs(gen_w) >= 20 and not stale
    p_node, p_hub = _trim(POS_GEN, INV, 58, HUB_PAD)
    d.line([p_node, p_hub], fill=C["gen"] if active else CARD, width=3)
    if active:                                   # generator feeds the inverter (inward)
        _comets(d, p_node, p_hub, C["gen"], GLOW["gen"], now)
    icon = ICONS.get("gen")
    if icon is not None:
        iw, ih = icon.size
        img.paste(icon, (int(gx - iw / 2), int(gy - 46 - ih / 2)), icon)
    d.text((gx, gy - 4), lbl["gen"], font=F_SMB.font_variant(size=22), fill=C["gen"], anchor="mm")
    d.text((gx, gy + 28), pw(gen_w), font=F_LBL.font_variant(size=40), fill=TXT, anchor="mm")
    gy2 = gy + 58
    gen_v = numf(ex.get("gen_v"))
    if gen_v is not None:
        volt_pill(d, gx, gy2, f"{gen_v:.0f} V", volt_color(gen_v))
        gy2 += 24
    gen_today = numf(ex.get("gen_today"))
    if gen_today is not None:
        d.text((gx, gy2 + 10), f"{tr(lang, 'today')} {pe(gen_today)}", font=F_SM, fill=SUB, anchor="mm")


# ---- standard theme (the default; the previous single layout) -------------

def _render_standard(img, d, v, ex, ts, stale, lbl, lang, bg=BG):
    pv, batt, grid, load = (v.get(k, 0.0) for k in ("pv", "batt", "grid", "load"))
    soc = v.get("soc", 0.0)
    gen = numf(v.get("gen")) or 0.0
    has_gen = gen_present(v, ex)

    # key -> (watts, flows toward inverter?)
    flows = {"pv": (pv, True), "batt": (batt, batt > 0), "grid": (grid, grid > 0), "load": (load, False)}
    now = time.time()
    for k, (w, inward) in flows.items():
        active = abs(w) >= 20 and not stale
        # trim both ends so the line floats between the node's icon/text and the hub
        p_node, p_hub = _trim(POS[k], INV, NODE_PAD[k], HUB_PAD)
        d.line([p_node, p_hub], fill=C[k] if active else CARD, width=3)
        if active:
            src, dst = (p_node, p_hub) if inward else (p_hub, p_node)
            _comets(d, src, dst, C[k], GLOW[k], now)

    if has_gen:
        _gen_node(d, img, lbl, ex, gen, stale, now, lang)

    faulted = _hub(d, img, ex, stale, lang, INV[0], INV[1], bg=bg)
    hubw = 480            # open space between the Grid/Home nodes
    if faulted:
        label = f"{tr(lang, 'fault')}: {str(ex.get('inv_fault')).strip()}"
        pf = fit(d, label, F_SM, hubw - 24)
        tw, py = d.textlength(label, font=pf), INV[1] + 113
        d.rounded_rectangle((INV[0] - tw / 2 - 12, py - 15, INV[0] + tw / 2 + 12, py + 15),
                            15, fill="#3a0f0f", outline=RED, width=1)
        d.text((INV[0], py), label, font=pf, fill=RED, anchor="mm")

    _title(d, lbl)

    # Solar: horizontal header + today's yield (a total -> dim grey)
    pv_today = numf(ex.get("pv_today"))
    node_h(d, img, "pv", lbl["pv"], pw(pv),
           f"{tr(lang, 'today')} {pe(pv_today)}" if pv_today is not None else None)

    # Grid: status (accent/red, bold) + voltage pill, and today's energy with a
    # direction arrow (-> importing / <- exporting)
    gstatus = _grid_status(grid, lang)
    grid_off = ex.get("grid_on") == "off"
    imp_today = numf(ex.get("import_today"))
    arrow = "←" if grid < -20 else "→"          # <- export / -> import
    grid_total = f"{arrow} {tr(lang, 'today')} {pe(imp_today)}" if imp_today is not None else None
    grid_v = numf(ex.get("grid_v"))
    gpill = (f"{grid_v:.0f} V", volt_color(grid_v)) if grid_v is not None else None
    node(d, img, "grid", lbl["grid"], pw(grid),
         tr(lang, "offline") if grid_off else gstatus, grid_total,
         sub_fill=RED if grid_off else C["grid"], sub_font=F_SMB, sub_pill=gpill)

    # Home: voltage pill under the power value + today's consumption
    load_today = numf(ex.get("load_today"))
    load_v = numf(ex.get("load_v"))
    hpill = (f"{load_v:.0f} V", volt_color(load_v)) if load_v is not None else None
    node(d, img, "load", lbl["load"], pw(load),
         f"{tr(lang, 'today')} {pe(load_today)}" if load_today is not None else None, mid_pill=hpill)

    # Battery: status line (SOC % · state · temp, accent + bold) plus SOC bar
    bstate = _batt_state(batt, lang)
    batt_temp = numf(ex.get("batt_temp"))
    bsub = f"{soc:.0f}%  ·  {bstate}" + (f"  ·  {batt_temp:.0f}°C" if batt_temp is not None else "")
    node_h(d, img, "batt", lbl["batt"], pw(batt), bsub, soc=soc,
           sub_fill=C["batt"], sub_font=F_SMB)

    outage_panel(d, ex, lang)                # power-outage schedule above Grid (if configured)
    _freshness(d, ts, stale, lang)


# ---- simple theme (the first-app card-block layout) -----------------------

def _simple_card(d, key, label, value, sub=None, soc=None, volt=None):
    x, y = POS[key]
    box = (x - NW / 2, y - NH / 2, x + NW / 2, y + NH / 2)
    d.rounded_rectangle(box, 28, fill=CARD)
    d.text((x, y - 46), label, font=F_LBL, fill=C[key], anchor="mm")
    d.text((x, y), value, font=fit(d, value, F_VAL, NW - 2 * PAD), fill=TXT, anchor="mm")
    # sub line (status) with an optional voltage pill to its right
    if sub and volt:
        sf = fit(d, sub, F_SM, NW - 2 * PAD - 70)
        tw = d.textlength(sub, font=sf)
        pw2 = d.textlength(volt[0], font=F_SMB.font_variant(size=15)) + 16
        sx = x - (tw + 10 + pw2) / 2
        d.text((sx, y + 42), sub, font=sf, fill=SUB, anchor="lm")
        volt_pill(d, sx + tw + 10 + pw2 / 2, y + 42, volt[0], volt[1])
    elif volt:
        volt_pill(d, x, y + 42, volt[0], volt[1])
    elif sub:
        d.text((x, y + 42), sub, font=fit(d, sub, F_SM, NW - 2 * PAD), fill=SUB, anchor="mm")
    if soc is not None:
        x0, x1, yb = box[0] + 22, box[2] - 22, box[3] - 12
        d.rounded_rectangle((x0, yb - 6, x1, yb), 3, fill=TRACK)
        fw = (x1 - x0) * max(0, min(soc, 100)) / 100
        if fw >= 6:
            d.rounded_rectangle((x0, yb - 6, x0 + fw, yb), 3, fill=C[key])


def _simple_gen_card(d, img, lbl, ex, gen_w):
    """Small generator card in the lower-right open space."""
    gx, gy = POS_GEN_SIMPLE
    gen_v = numf(ex.get("gen_v"))
    bw, bh = 200, (150 if gen_v is not None else 132)
    box = (gx - bw / 2, gy - bh / 2, gx + bw / 2, gy + bh / 2)
    d.rounded_rectangle(box, 24, fill=CARD)
    icon = ICONS.get("gen")
    if icon is not None:
        iw, ih = icon.size
        img.paste(icon, (int(gx - iw / 2), int(box[1] + 8)), icon)
    d.text((gx, box[1] + 82), lbl["gen"], font=F_SMB.font_variant(size=20), fill=C["gen"], anchor="mm")
    vy = box[3] - (36 if gen_v is not None else 22)
    d.text((gx, vy), pw(gen_w), font=F_VAL.font_variant(size=34), fill=TXT, anchor="mm")
    if gen_v is not None:
        volt_pill(d, gx, box[3] - 14, f"{gen_v:.0f} V", volt_color(gen_v))


def _render_simple(img, d, v, ex, ts, stale, lbl, lang, bg=BG):
    pv, batt, grid, load = (v.get(k, 0.0) for k in ("pv", "batt", "grid", "load"))
    soc = v.get("soc", 0.0)
    gen = numf(v.get("gen")) or 0.0
    has_gen = gen_present(v, ex)

    flows = {"pv": (pv, True), "batt": (batt, batt > 0), "grid": (grid, grid > 0), "load": (load, False)}
    phase = (time.time() * 0.3) % 1.0        # wall-clock drift (v1 comet style)
    for k, (w, inward) in flows.items():
        active = abs(w) >= 20 and not stale
        d.line([POS[k], INV], fill=C[k] if active else CARD, width=3)
        if active:
            (x0, y0), (x1, y1) = (POS[k], INV) if inward else (INV, POS[k])
            dx, dy = x1 - x0, y1 - y0
            for c in range(3):                               # 3 comets per line
                head = (phase + c / 3) % 1
                for j in range(5):                           # j=0 head, j>0 dim trailing dots
                    t = head - j * 0.05
                    if t < 0:
                        continue
                    x, y = x0 + dx * t, y0 + dy * t
                    r = 8 - j * 1.6
                    if r <= 0:
                        continue
                    if j == 0:
                        d.ellipse((x - r - 3, y - r - 3, x + r + 3, y + r + 3), fill=GLOW[k])
                        d.ellipse((x - r, y - r, x + r, y + r), fill=TXT)
                    else:
                        d.ellipse((x - r, y - r, x + r, y + r), fill=GLOW[k])

    if has_gen:
        # faint diagonal connector + a small card
        p_node, p_hub = _trim(POS_GEN_SIMPLE, INV, 100, HUB_PAD)
        d.line([p_node, p_hub], fill=CARD if abs(gen) < 20 or stale else C["gen"], width=3)
        _simple_gen_card(d, img, lbl, ex, gen)

    _hub(d, img, ex, stale, lang, INV[0], INV[1], pills=False, bg=bg)

    _title(d, lbl)
    grid_v = numf(ex.get("grid_v"))
    load_v = numf(ex.get("load_v"))
    gpill = (f"{grid_v:.0f} V", volt_color(grid_v)) if grid_v is not None else None
    hpill = (f"{load_v:.0f} V", volt_color(load_v)) if load_v is not None else None
    gstatus = tr(lang, "offline") if ex.get("grid_on") == "off" else _grid_status(grid, lang)
    _simple_card(d, "pv", lbl["pv"], pw(pv))
    _simple_card(d, "grid", lbl["grid"], pw(grid), gstatus, volt=gpill)
    _simple_card(d, "load", lbl["load"], pw(load), volt=hpill)
    _simple_card(d, "batt", lbl["batt"], pw(batt), f"{soc:.0f}%  ·  {_batt_state(batt, lang)}", soc)
    outage_panel(d, ex, lang)                 # power-outage schedule below the Grid card
    _freshness(d, ts, stale, lang)


# ---- zones theme (quadrant layout around the hub) -------------------------

ZM = 0                        # outer margin — zones bleed to the camera edges
ZTOP = 0                      # no title band: zones start at the very top
ZBOT = H
ZCX, ZCY = 640, (ZTOP + ZBOT) // 2
ZGAP = 10                     # half-gap between adjacent zones (the flow channel)
ZRAD = 0                      # square corners (full-screen zones, no rounding)

# generator "goblet": a central bottom block (body) joined to the inverter by a
# narrow neck/trunk. Battery and Home stay full side-quadrants that meet under
# the hub, so each still connects to the inverter beside the neck.
GEN_BODY_HW = 170             # half-width of the generator body
GEN_NECK_HW = 32              # half-width of the neck/trunk
GEN_BODY_TOP = ZCY + 130      # where the neck flares into the body
GEN_RAD = 14                  # body corner radius (top corners read as a goblet)
GEN_GAP = 2 * ZGAP            # goblet gap ring == the gap between the other zones


def _quads(has_gen):
    """Zone rectangles: (key, (x0,y0,x1,y1), content-centre). Battery and Home are
    always the full bottom side-quadrants (they meet under the hub). When present,
    the Generator is a central goblet overlaid on top — its rect here is the body
    block, used only for content placement; its shape is drawn in `_gen_overlay`."""
    xl0, xl1 = ZM, ZCX - ZGAP
    xr0, xr1 = ZCX + ZGAP, W - ZM
    yt0, yt1 = ZTOP, ZCY - ZGAP
    yb0, yb1 = ZCY + ZGAP, ZBOT
    quads = [
        ("pv", (xl0, yt0, xl1, yt1)),
        ("grid", (xr0, yt0, xr1, yt1)),
        ("batt", (xl0, yb0, xl1, yb1)),
        ("load", (xr0, yb0, xr1, yb1)),
    ]
    if has_gen:
        quads.append(("gen", (ZCX - GEN_BODY_HW, GEN_BODY_TOP, ZCX + GEN_BODY_HW, ZBOT)))
    return [(key, r, ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)) for key, r in quads]


def _inner_edges(key, rect):
    """Segments (far_point -> hub-nearest corner) along the zone's inner borders."""
    x0, y0, x1, y1 = rect
    cx_in = x1 if abs(x1 - ZCX) < abs(x0 - ZCX) else x0
    cy_in = y1 if abs(y1 - ZCY) < abs(y0 - ZCY) else y0
    cx_out = x0 if cx_in == x1 else x1
    cy_out = y0 if cy_in == y1 else y1
    corner = (cx_in, cy_in)
    return [((cx_out, cy_in), corner), ((cx_in, cy_out), corner)]


def _radial_brightness(cx, cy, maxd, lo=0.10, hi=0.60):
    """Low-res radial brightness map (bright at the hub, dark at the edges)."""
    sw, sh = W // 5, H // 5
    g = Image.new("L", (sw, sh))
    px = g.load()
    for yy in range(sh):
        fy = yy * 5
        for xx in range(sw):
            fx = xx * 5
            dist = math.hypot(fx - cx, fy - cy)
            b = hi - (hi - lo) * min(1.0, dist / maxd)
            px[xx, yy] = int(max(0.0, min(1.0, b)) * 255)
    return g.resize((W, H), Image.BILINEAR)


@lru_cache(maxsize=8)
def _zones_base(has_gen, bg=BG):
    """Static zones background: dim radial accent fills only (no borders — the
    inner borders are drawn per-frame as the animated flow tracks). Cached per
    (gen-presence, background) since geometry/colour don't change frame to frame."""
    base = Image.new("RGB", (W, H), bg)
    bright = _radial_brightness(ZCX, ZCY, maxd=math.hypot(W / 2, (ZBOT - ZTOP) / 2))
    bmap = Image.merge("RGB", (bright, bright, bright))
    for key, r, _c in _quads(has_gen):
        if key == "gen":                     # drawn separately as the goblet overlay
            continue
        tint = ImageChops.multiply(Image.new("RGB", (W, H), C[key]), bmap)
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle(r, ZRAD, fill=255)
        base.paste(tint, (0, 0), mask)
    return base


def _gen_masks():
    """(goblet, gap) alpha masks for the generator: neck/trunk + rounded body, and
    the same silhouette grown by ZGAP to carve a clean gap from Battery/Home."""
    nb = (ZCX - GEN_NECK_HW, ZCY, ZCX + GEN_NECK_HW, GEN_BODY_TOP + GEN_RAD)
    bb = (ZCX - GEN_BODY_HW, GEN_BODY_TOP, ZCX + GEN_BODY_HW, ZBOT + GEN_RAD)
    goblet = Image.new("L", (W, H), 0)
    dg = ImageDraw.Draw(goblet)
    dg.rectangle(nb, fill=255)
    dg.rounded_rectangle(bb, GEN_RAD, fill=255)
    gap = Image.new("L", (W, H), 0)
    da = ImageDraw.Draw(gap)
    da.rectangle((nb[0] - GEN_GAP, nb[1], nb[2] + GEN_GAP, nb[3]), fill=255)
    da.rounded_rectangle((bb[0] - GEN_GAP, bb[1] - GEN_GAP, bb[2] + GEN_GAP, bb[3]),
                         GEN_RAD + GEN_GAP, fill=255)
    return goblet, gap


def _gen_outline():
    """Border segments (bottom_point -> top_point) tracing the visible goblet
    outline: each body side, its flare into the neck, and the neck side up to the
    hub. The pulse runs bottom -> top (generator feeding the inverter), matching
    the flowing borders on every other zone."""
    bx_l, bx_r = ZCX - GEN_BODY_HW, ZCX + GEN_BODY_HW
    nx_l, nx_r = ZCX - GEN_NECK_HW, ZCX + GEN_NECK_HW
    ny = ZCY + math.sqrt(max(0.0, 62 ** 2 - GEN_NECK_HW ** 2))   # neck meets the hub ring
    segs = []
    for bx, nx in ((bx_l, nx_l), (bx_r, nx_r)):
        segs.append(((bx, ZBOT), (bx, GEN_BODY_TOP)))           # body side, up
        segs.append(((bx, GEN_BODY_TOP), (nx, GEN_BODY_TOP)))   # flare, inward
        segs.append(((nx, GEN_BODY_TOP), (nx, ny)))             # neck side, up to the hub
    return segs


@lru_cache(maxsize=8)
def _gen_overlay(bg):
    """Static generator goblet: a ZGAP-wide background ring around a radial-tinted
    gold body+neck. Returned with its gap mask for a single masked paste per frame."""
    goblet, gap = _gen_masks()
    ov = Image.new("RGB", (W, H), bg)
    bright = _radial_brightness(ZCX, ZCY, maxd=math.hypot(W / 2, (ZBOT - ZTOP) / 2))
    bmap = Image.merge("RGB", (bright, bright, bright))
    tint = ImageChops.multiply(Image.new("RGB", (W, H), C["gen"]), bmap)
    ov.paste(tint, (0, 0), goblet)
    return ov, gap


def _zone_node(d, img, key, label, value, cx, cy, sub=None, sub_fill=SUB, volt=None,
               maxw=300, soc=None):
    """Zone content: icon on the left, name over power to its right, sub below.
    `soc` (0-100) adds a charging/discharging progress bar under the sub line."""
    icon = ICONS.get(key)
    iw, ih = (icon.size if icon is not None else (0, 0))
    lf = fit(d, label, F_LBL, maxw - 90)
    vf = fit(d, value, F_VAL, maxw - 90)
    block = max(d.textlength(value, font=vf), d.textlength(label, font=lf))
    gap = 18 if icon is not None else 0
    left = cx - (iw + gap + block) / 2
    hy = cy - (26 if soc is not None else 16)   # header centre (lift a touch when a bar follows)
    if icon is not None:
        img.paste(icon, (int(left), int(hy - ih / 2)), icon)
    tx = left + iw + gap
    # slightly bigger gap between the name and the power value (±23 vs the old ±19)
    d.text((tx, hy - 23), label, font=lf, fill=C[key], anchor="lm")
    d.text((tx, hy + 23), value, font=vf, fill=TXT, anchor="lm")
    sy = hy + 66
    if sub and volt:
        sf = fit(d, sub, F_SMB, maxw - 70)
        tw = d.textlength(sub, font=sf)
        pw2 = d.textlength(volt[0], font=F_SMB.font_variant(size=15)) + 16
        sx = cx - (tw + 10 + pw2) / 2
        d.text((sx, sy), sub, font=sf, fill=sub_fill, anchor="lm")
        volt_pill(d, sx + tw + 10 + pw2 / 2, sy, volt[0], volt[1])
    elif volt:
        volt_pill(d, cx, sy, volt[0], volt[1])
    elif sub:
        d.text((cx, sy), sub, font=fit(d, sub, F_SMB, maxw), fill=sub_fill, anchor="mm")
    if soc is not None:
        bw, yb = min(260, maxw - 20), sy + 34
        x0, x1 = cx - bw / 2, cx + bw / 2
        d.rounded_rectangle((x0, yb - 7, x1, yb), 3.5, fill=TRACK)
        fw = bw * max(0, min(soc, 100)) / 100
        if fw >= 7:
            d.rounded_rectangle((x0, yb - 7, x0 + fw, yb), 3.5, fill=C[key])


def _zone_outage(d, ex, lang, rect, bg=BG):
    """Compact outage badge pinned to the bottom of the Grid zone."""
    info = _outage_info(ex, lang)
    if info is None:
        return
    sc, label, l2, _l3 = info
    cx = (rect[0] + rect[2]) / 2
    maxw = (rect[2] - rect[0]) - 40
    lf = fit(d, label, F_SMB.font_variant(size=17), maxw - 70)
    f2 = fit(d, l2, F_SM, maxw)
    tw = d.textlength(label, font=lf)
    cw = min(maxw, max(18 + tw, d.textlength(l2, font=f2)) + 36)
    y0 = rect[3] - 76
    d.rounded_rectangle((cx - cw / 2, y0, cx + cw / 2, y0 + 58), 14, fill=bg, outline=sc, width=2)
    gx = cx - (16 + tw) / 2
    d.ellipse((gx, y0 + 13, gx + 11, y0 + 24), fill=sc)
    d.text((gx + 18, y0 + 18), label, font=lf, fill=sc, anchor="lm")
    d.text((cx, y0 + 42), l2, font=f2, fill=TXT, anchor="mm")


def _zones_freshness(d, ts, stale, lang, rect):
    """Freshness indicator (dot + 'Updated HH:MM:SS') pinned to the top-right of
    the Grid zone — the zones theme has no title bar to carry it."""
    dot = RED if stale else LIVE
    txt = tr(lang, "nodata") if stale else tr(lang, "updated") + " " + \
        time.strftime("%H:%M:%S", time.localtime(ts))
    rx, ry = rect[2] - 22, rect[1] + 30
    d.text((rx, ry), txt, font=F_SM, fill=RED if stale else SUB, anchor="rm")
    tw = d.textlength(txt, font=F_SM)
    d.ellipse((rx - tw - 20, ry - 6, rx - tw - 8, ry + 6), fill=dot)


def _render_zones(img, d, v, ex, ts, stale, lbl, lang, bg=BG):
    pv, batt, grid, load = (v.get(k, 0.0) for k in ("pv", "batt", "grid", "load"))
    soc = v.get("soc", 0.0)
    gen = numf(v.get("gen")) or 0.0
    has_gen = gen_present(v, ex)

    img.paste(_zones_base(has_gen, bg), (0, 0))
    quads = {key: (r, c) for key, r, c in _quads(has_gen)}
    now = time.time()

    # flow on the inner borders: a flowing pulse runs toward the hub-nearest corner
    # for inward power, outward for outward power. Battery/Home meet under the hub.
    flows = {"pv": (pv, True), "grid": (grid, grid > 0), "batt": (batt, batt > 0),
             "load": (load, False)}
    for key, (w, inward) in flows.items():
        rect, _c = quads[key]
        active = abs(w) >= 20 and not stale
        for far, corner in _inner_edges(key, rect):
            if active:
                src, dst = (far, corner) if inward else (corner, far)
                _flow_pulse(d, src, dst, C[key], GLOW[key], now)
            else:
                d.line([far, corner], fill=CARD, width=4)

    # Generator goblet: stamp the gold body+neck (covering the Battery/Home borders
    # that run under it), then run the flowing border up the goblet outline into
    # the inverter, consistent with the other zones' borders.
    if has_gen:
        ov, gm = _gen_overlay(bg)
        img.paste(ov, (0, 0), gm)
        g_active = abs(gen) >= 20 and not stale
        for lo, hi in _gen_outline():
            if g_active:                         # generator feeds the inverter (upward)
                _flow_pulse(d, lo, hi, C["gen"], GLOW["gen"], now)
            else:
                d.line([lo, hi], fill=CARD, width=4)

    # zone contents (icon left, name+power right, sub below)
    pv_today = numf(ex.get("pv_today"))
    _zone_node(d, img, "pv", lbl["pv"], pw(pv), *quads["pv"][1],
               sub=f"{tr(lang, 'today')} {pe(pv_today)}" if pv_today is not None else None, maxw=560)

    grid_off = ex.get("grid_on") == "off"
    grid_v = numf(ex.get("grid_v"))
    gpill = (f"{grid_v:.0f} V", volt_color(grid_v)) if grid_v is not None else None
    gstatus = tr(lang, "offline") if grid_off else _grid_status(grid, lang)
    _zone_node(d, img, "grid", lbl["grid"], pw(grid), *quads["grid"][1],
               sub=gstatus, sub_fill=RED if grid_off else C["grid"], volt=gpill, maxw=560)
    _zone_outage(d, ex, lang, quads["grid"][0], bg=bg)

    # with a generator, keep Battery/Home content clear of the central goblet by
    # centring each in the space beside it (instead of the full-quadrant centre)
    gen_edge = GEN_BODY_HW + ZGAP
    batt_cx = (ZM + (ZCX - gen_edge)) / 2 if has_gen else quads["batt"][1][0]
    load_cx = ((ZCX + gen_edge) + (W - ZM)) / 2 if has_gen else quads["load"][1][0]
    batt_maxw = (ZCX - gen_edge - ZM - 24) if has_gen else (quads["batt"][0][2] - quads["batt"][0][0] - 24)
    load_maxw = ((W - ZM) - (ZCX + gen_edge) - 24) if has_gen else (quads["load"][0][2] - quads["load"][0][0] - 24)

    bstate = _batt_state(batt, lang)
    batt_temp = numf(ex.get("batt_temp"))
    bsub = f"{soc:.0f}%  ·  {bstate}" + (f"  ·  {batt_temp:.0f}°C" if batt_temp is not None else "")
    _zone_node(d, img, "batt", lbl["batt"], pw(batt), batt_cx, quads["batt"][1][1],
               sub=bsub, sub_fill=C["batt"], soc=soc, maxw=batt_maxw)

    load_v = numf(ex.get("load_v"))
    hpill = (f"{load_v:.0f} V", volt_color(load_v)) if load_v is not None else None
    _zone_node(d, img, "load", lbl["load"], pw(load), load_cx, quads["load"][1][1],
               sub=f"{tr(lang, 'today')} {pe(load_today)}" if (load_today := numf(ex.get("load_today"))) is not None else None,
               volt=hpill, maxw=load_maxw)

    if has_gen:
        gen_v = numf(ex.get("gen_v"))
        genpill = (f"{gen_v:.0f} V", volt_color(gen_v)) if gen_v is not None else None
        _zone_node(d, img, "gen", lbl["gen"], pw(gen), *quads["gen"][1],
                   volt=genpill, maxw=(2 * GEN_BODY_HW - 28))

    _hub(d, img, ex, stale, lang, ZCX, ZCY, bg=bg)
    _zones_freshness(d, ts, stale, lang, quads["grid"][0])


# ---- public entry point ---------------------------------------------------

def render(v, ex, ts, stale, labels=None, theme="standard", lang="en", bg=None):
    """Draw one frame and return JPEG bytes.

    v      -- {"pv","batt","grid","load","soc","gen"} in watts / percent
              (inversions already applied by the caller).
    ex     -- extras snapshot (raw HA state strings keyed by role; see const.EXTRA_KEYS).
    ts     -- epoch seconds of the most recent value update (0 if never).
    stale  -- True when the data is considered stale (drives the "NO DATA" state).
    labels -- optional {"title","pv","grid","load","batt","gen"} display-name overrides.
    theme  -- "simple" | "standard" | "zones".
    lang   -- "en" | "uk": on-diagram text + default node labels.
    bg     -- optional canvas background colour ('#rrggbb' or 'r,g,b'); defaults to black.
    """
    if lang not in DEFAULT_LABELS_BY_LANG:
        lang = "en"
    # localised default labels, with user overrides winning where customised
    lbl = dict(DEFAULT_LABELS_BY_LANG[lang])
    for k, val in (labels or {}).items():
        if val and val != EN_LABELS.get(k):
            lbl[k] = val

    bg_rgb = _hex(bg) if bg else _hex(BG)      # normalise to a concrete RGB tuple
    img = Image.new("RGB", (W, H), bg_rgb)
    d = ImageDraw.Draw(img)
    if theme == "simple":
        _render_simple(img, d, v, ex, ts, stale, lbl, lang, bg=bg_rgb)
    elif theme == "zones":
        _render_zones(img, d, v, ex, ts, stale, lbl, lang, bg=bg_rgb)
    else:
        _render_standard(img, d, v, ex, ts, stale, lbl, lang, bg=bg_rgb)

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()
