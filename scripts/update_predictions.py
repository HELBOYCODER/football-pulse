#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Football Pulse — data pipeline (100% free, no API keys).

Sources (public, no key):
  * ESPN soccer scoreboard:  https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard?dates=YYYYMMDD
  * ESPN soccer standings:   https://site.api.espn.com/apis/v2/sports/soccer/{league}/standings
  * ESPN team logos:         https://a.espncdn.com/i/teamlogos/soccer/500/{teamId}.png

What it does on every run:
  1. Pulls yesterday + today + next 5 days of fixtures for the big European leagues.
  2. Builds a transparent statistical model (Poisson attack/defence + recent form + home edge),
     blended 60/40 with the implied probability from the DraftKings moneyline ESPN publishes
     (when odds exist — otherwise the prediction is honestly labelled "model only").
  3. Applies the product rules:
       - one main prediction per match,
       - a straight win below 65% is converted to "win or draw" (double chance),
       - daily mix = top 3 legs from distinct matches (target 82% per leg, real confidence shown).
  4. Stores every prediction in data/history.json before kick-off, scores finished matches
     (win / double-chance / over-under / BTTS + exact result) and writes yesterday's record.
  5. Writes data/predictions.json consumed by the static front-end.
"""

from __future__ import annotations

import gzip
import io
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from team_names import team_fa  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HISTORY_FILE = DATA_DIR / "history.json"
PREDICTIONS_FILE = DATA_DIR / "predictions.json"
TEAM_LOGO_DIR = ROOT / "icons" / "teams"

# Public-facing strings never mention upstream data brands: only the private
# pipeline below talks to them. Everything the site ships is generic.
PUBLIC_DATA_SOURCE = "داده‌های زندهٔ بازی‌ها • مدل آماری ۶۰٪ + شاخص بازار ۴۰٪"
_TEAM_LOGO_UPSTREAM = "https://a.espncdn.com/i/teamlogos/soccer/500/{team_id}.png"
_LOGO_URL_RX = re.compile(r"https?://[^\"'\s]*teamlogos/soccer/\d+/(\d+)\.png")
_BRAND_RULES = [
    (re.compile(r"ضریب بازار\s*\((?:[^)]*)\)"), "شاخص بازار"),
    (re.compile(r"ضریب بازار در ESPN موجود نبود", re.I), "شاخص بازار موجود نبود"),
    (re.compile(r"\bESPN\b", re.I), "داده‌های زندهٔ بازی‌ها"),
    (re.compile(r"\bespncdn\.com\b", re.I), ""),
    (re.compile(r"DraftKings", re.I), "شاخص بازار"),
]

TEHRAN = timezone(timedelta(hours=3, minutes=30))
MODEL_VERSION = "1.0"
WINDOW_FUTURE_DAYS = 5          # today .. today+5
MIN_STRAIGHT_WIN = 0.65         # rule: straight win below 65% is not published
MIN_DC = 0.55                   # below this, fall back to the safest goal market
MIX_MAX_LEGS = 3
MIX_TARGET = 0.82
MODEL_WEIGHT = 0.60
MARKET_WEIGHT = 0.40
SHRINK = 0.55                   # regress team strengths toward league average
HISTORY_KEEP_DAYS = 21

LEAGUES = [
    {"id": "eng.1", "nameFa": "لیگ برتر انگلیس", "short": "انگلیس"},
    {"id": "esp.1", "nameFa": "لالیگا", "short": "اسپانیا"},
    {"id": "ita.1", "nameFa": "سری آ", "short": "ایتالیا"},
    {"id": "fra.1", "nameFa": "لوشامپیونه", "short": "فرانسه"},
    {"id": "ger.1", "nameFa": "بوندسلیگا", "short": "آلمان"},
    {"id": "uefa.champions", "nameFa": "لیگ قهرمانان اروپا", "short": "اروپا"},
]
LEAGUE_FA = {l["id"]: l["nameFa"] for l in LEAGUES}

FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
J_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
            "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
WEEKDAYS_FA = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def fa(value) -> str:
    """Convert ASCII digits to Persian digits."""
    return str(value).translate(FA_DIGITS)


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def jalali(d: date):
    """Gregorian date -> (jy, jm, jd) Jalali."""
    gy, gm, gd = d.year, d.month, d.day
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = (355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100)
            + ((gy2 + 399) // 400) + gd + g_d_m[gm - 1])
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    return jy, jm, jd


def date_fa(d: date) -> str:
    _, jm, jd = jalali(d)
    return f"{fa(jd)} {J_MONTHS[jm - 1]}"


def weekday_fa(d: date) -> str:
    return WEEKDAYS_FA[d.weekday()]


def day_label(d: date, today: date) -> str:
    delta = (d - today).days
    if delta == 0:
        return "امروز"
    if delta == 1:
        return "فردا"
    if delta == -1:
        return "دیروز"
    return weekday_fa(d)


def pct(p: float) -> str:
    return f"{fa(int(round(p * 100)))}٪"


# --------------------------------------------------------------------------- #
# public-facing sanitising + local team logos
# --------------------------------------------------------------------------- #
def local_logo_path(team_id) -> str:
    tid = str(team_id or "").strip()
    return f"icons/teams/{tid}.png" if tid else ""


def localize_logo_url(value):
    if not isinstance(value, str):
        return value
    value = _LOGO_URL_RX.sub(lambda m: f"icons/teams/{m.group(1)}.png", value)
    return _LOGO_URL_RX.sub(lambda m: f"icons/teams/{m.group(1)}.png", value)


def clean_text(value: str) -> str:
    out = value
    for rx, rep in _BRAND_RULES:
        out = rx.sub(rep, out)
    return out


def ensure_local_logo(team_id) -> str:
    """Make sure icons/teams/{id}.png exists locally; fetch it once if missing."""
    tid = str(team_id or "").strip()
    if not tid:
        return ""
    dest = TEAM_LOGO_DIR / f"{tid}.png"
    if not dest.exists():
        try:
            req = urllib.request.Request(
                _TEAM_LOGO_UPSTREAM.format(team_id=tid),
                headers={"User-Agent": "FootballPulse-DataBot/1.0 (static site asset loader)"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            TEAM_LOGO_DIR.mkdir(parents=True, exist_ok=True)
            saved = False
            try:
                from PIL import Image  # optional: shrink when Pillow is available
                im = Image.open(io.BytesIO(data)).convert("RGBA")
                im.thumbnail((128, 128), Image.LANCZOS)
                im.save(dest, optimize=True)
                saved = True
            except Exception:
                saved = False
            if not saved:
                dest.write_bytes(data)
        except Exception as exc:  # logo is cosmetic; never fail the run for it
            print(f"  logo fetch failed for team {tid}: {exc}", file=sys.stderr)
    return local_logo_path(tid)


def sanitize_pred(pred):
    """Strip every upstream brand / link from a stored prediction snapshot."""
    if not isinstance(pred, dict):
        return pred
    pred.pop("link", None)
    pred.pop("marketProvider", None)
    for key, id_key in (("homeLogo", "homeId"), ("awayLogo", "awayId")):
        val = pred.get(key)
        if isinstance(val, str) and val:
            pred[key] = localize_logo_url(val)
        elif pred.get(id_key):
            pred[key] = local_logo_path(pred[id_key])
    if isinstance(pred.get("analysis"), str):
        pred["analysis"] = clean_text(pred["analysis"])
    return pred


def sanitize_history(hist: dict):
    for entry in (hist.get("entries") or {}).values():
        if isinstance(entry, dict) and isinstance(entry.get("pred"), dict):
            sanitize_pred(entry["pred"])
    return hist


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def fetch_json(url: str, retries: int = 3, timeout: int = 25):
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "FootballPulse-DataBot/1.0 (static GitHub Pages site; python-urllib)",
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            return json.loads(body.decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError) as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"fetch failed: {url} ({last_err})")


def fetch_standings(league_id: str) -> dict:
    url = f"https://site.api.espn.com/apis/v2/sports/soccer/{league_id}/standings"
    j = fetch_json(url)
    raw_entries = []
    for child in j.get("children") or []:
        raw_entries.extend((child.get("standings") or {}).get("entries") or [])
    if not raw_entries and isinstance(j.get("standings"), dict):
        raw_entries = j["standings"].get("entries") or []
    table = {}
    for e in raw_entries:
        team = e.get("team") or {}
        tid = str(team.get("id") or "")
        if not tid:
            continue
        st = {s.get("name"): s.get("value") for s in e.get("stats") or []}
        table[tid] = {
            "id": tid,
            "name": team.get("displayName") or "",
            "gp": float(st.get("gamesPlayed") or 0),
            "w": float(st.get("wins") or 0),
            "d": float(st.get("ties") or 0),
            "l": float(st.get("losses") or 0),
            "gf": float(st.get("pointsFor") or 0),
            "ga": float(st.get("pointsAgainst") or 0),
            "pts": float(st.get("points") or 0),
            "rank": int(st.get("rank") or 0),
        }
    return table


def league_average(table: dict) -> float:
    rows = [t for t in table.values() if t["gp"] > 0]
    if not rows:
        return 1.35
    avg = sum(t["gf"] for t in rows) / sum(t["gp"] for t in rows)
    return avg if 0.5 < avg < 2.8 else 1.35


# --------------------------------------------------------------------------- #
# parsing ESPN events
# --------------------------------------------------------------------------- #
def american_to_prob(value):
    try:
        o = float(str(value).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if o > 0:
        return 100.0 / (o + 100.0)
    if o < 0:
        return (-o) / ((-o) + 100.0)
    return None


def parse_odds(comp: dict):
    """Extract de-vigged moneyline + 2.5 total market (DraftKings via ESPN) if present."""
    out = {"moneyline": None, "total": None, "provider": None}
    odds_list = comp.get("odds") or []
    if not odds_list or not isinstance(odds_list[0], dict):
        return out
    o = odds_list[0]
    provider = ((o.get("provider") or {}).get("displayName")) or None
    out["provider"] = provider

    def close_or_open(node):
        if not isinstance(node, dict):
            return None
        c = node.get("close") or node.get("open") or {}
        return c.get("odds")

    ml = o.get("moneyline") or {}
    if isinstance(ml, dict):
        h, a, d = close_or_open(ml.get("home")), close_or_open(ml.get("away")), close_or_open(ml.get("draw"))
        ph, pa, pd = american_to_prob(h), american_to_prob(a), american_to_prob(d)
        if ph and pa and pd:
            s = ph + pa + pd
            out["moneyline"] = {"home": ph / s, "draw": pd / s, "away": pa / s}

    t = o.get("total") or {}
    if isinstance(t, dict):
        over = (t.get("over") or {}).get("close") or (t.get("over") or {}).get("open") or {}
        under = (t.get("under") or {}).get("close") or (t.get("under") or {}).get("open") or {}
        line = None
        try:
            line = float(str(over.get("line") or under.get("line") or "").lstrip("ou"))
        except ValueError:
            line = None
        po, pu = american_to_prob(over.get("odds")), american_to_prob(under.get("odds"))
        if line is not None and po and pu:
            s = po + pu
            out["total"] = {"line": line, "over": po / s, "under": pu / s}
    return out


def normalize_event(ev: dict, league_id: str):
    comps = ev.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    home = away = None
    for c in comp.get("competitors") or []:
        side = c.get("homeAway")
        team = c.get("team") or {}
        entry = {
            "id": str(team.get("id") or ""),
            "name": team.get("displayName") or "",
            "short": team.get("shortDisplayName") or team.get("name") or "",
            "logo": ensure_local_logo(team.get("id")),
            "form": (c.get("form") or "").strip(),
            "score": c.get("score"),
            "winner": bool(c.get("winner")),
        }
        if side == "home":
            home = entry
        elif side == "away":
            away = entry
    if not home or not away:
        return None
    kickoff = ev.get("date") or comp.get("date")
    try:
        kick_dt = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
    except Exception:
        return None
    st = (ev.get("status") or {})
    stype = st.get("type") or {}
    return {
        "id": str(ev.get("id")),
        "leagueId": league_id,
        "leagueFa": LEAGUE_FA.get(league_id, league_id),
        "kickoff": kick_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kickoffTehran": kick_dt.astimezone(TEHRAN),
        "state": stype.get("state") or "pre",          # pre | in | post
        "completed": bool(stype.get("completed")),
        "statusName": stype.get("name") or "",
        "statusDetail": stype.get("shortDetail") or stype.get("detail") or "",
        "home": home,
        "away": away,
        "odds": parse_odds(comp),
    }


# --------------------------------------------------------------------------- #
# the model
# --------------------------------------------------------------------------- #
def form_score(form: str):
    f = (form or "").strip().upper()[:5]
    if not f:
        return None
    pts_map = {"W": 3, "D": 1, "L": 0}
    weights = [1.0, 0.8, 0.6, 0.4, 0.2][: len(f)]
    total_w = sum(weights)
    if total_w == 0:
        return None
    return sum(pts_map.get(ch, 0) * w for ch, w in zip(f, weights)) / (3.0 * total_w)


def team_profile(team_id: str, table: dict, avg: float, form: str) -> dict:
    t = table.get(str(team_id))
    if t and t["gp"] > 0:
        # regress attack/defence strengths toward the league average (small samples are noisy)
        att = 1.0 + SHRINK * (clamp((t["gf"] / t["gp"]) / avg, 0.30, 2.20) - 1.0)
        dfn = 1.0 + SHRINK * (clamp((t["ga"] / t["gp"]) / avg, 0.30, 2.20) - 1.0)
        base = {
            "rank": t["rank"], "pts": int(round(t["pts"])), "gp": int(round(t["gp"])),
            "gf": int(round(t["gf"])), "ga": int(round(t["ga"])),
            "w": int(round(t["w"])), "d": int(round(t["d"])), "l": int(round(t["l"])),
        }
    else:
        att = dfn = 1.0
        base = {"rank": 0, "pts": 0, "gp": 0, "gf": 0, "ga": 0, "w": 0, "d": 0, "l": 0}
    fs = form_score(form)
    form_factor = clamp(1.0 + 0.18 * (fs - 0.45), 0.94, 1.06) if fs is not None else 1.0
    base.update({"att": att, "def": dfn, "formFactor": form_factor, "form": (form or "").upper()})
    return base


def poisson(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def run_model(home_prof: dict, away_prof: dict, avg: float, market: dict):
    """Return raw model probabilities, expected goals and the most likely scoreline."""
    lam_h = clamp(avg * home_prof["att"] * away_prof["def"] * 1.12 * home_prof["formFactor"], 0.30, 3.00)
    lam_a = clamp(avg * away_prof["att"] * home_prof["def"] * 0.90 * away_prof["formFactor"], 0.25, 3.00)
    # rule: a weak-scoring away side is penalised a bit further
    if away_prof["att"] < 0.85:
        lam_a = clamp(lam_a * 0.88, 0.20, 3.60)

    ph = pd = pa = over = btts = 0.0
    best = (0, 0, -1.0)
    hp = [poisson(i, lam_h) for i in range(11)]
    ap = [poisson(j, lam_a) for j in range(11)]
    for i in range(11):
        for j in range(11):
            p = hp[i] * ap[j]
            if p > best[2]:
                best = (i, j, p)
            if i > j:
                ph += p
            elif i == j:
                pd += p
            else:
                pa += p
            if i + j >= 3:
                over += p
            if i >= 1 and j >= 1:
                btts += p
    s = ph + pd + pa
    return {
        "lamHome": lam_h, "lamAway": lam_a,
        "home": ph / s, "draw": pd / s, "away": pa / s,
        "over": over, "under": 1.0 - over,
        "bttsYes": btts, "bttsNo": 1.0 - btts,
        "score": {"home": best[0], "away": best[1]},
    }


def blend_with_market(model: dict, market: dict):
    """60% model + 40% market implied (de-vigged) where the market exists."""
    final = {k: model[k] for k in ("home", "draw", "away", "over", "under", "bttsYes", "bttsNo")}
    market_probs = None
    basis = "model_only"
    if market and market.get("moneyline"):
        m = market["moneyline"]
        market_probs = {"home": m["home"], "draw": m["draw"], "away": m["away"]}
        for k in ("home", "draw", "away"):
            final[k] = MODEL_WEIGHT * model[k] + MARKET_WEIGHT * m[k]
        s = final["home"] + final["draw"] + final["away"]
        final["home"], final["draw"], final["away"] = final["home"] / s, final["draw"] / s, final["away"] / s
        basis = "market"
    if basis == "market" and market.get("total") and abs(market["total"]["line"] - 2.5) < 1e-6:
        final["over"] = MODEL_WEIGHT * model["over"] + MARKET_WEIGHT * market["total"]["over"]
        final["under"] = 1.0 - final["over"]
    return final, market_probs, basis


def choose_pick(final: dict, home_name: str, away_name: str) -> dict:
    ph, pd, pa = final["home"], final["draw"], final["away"]
    reasons = []
    if ph >= pa and ph >= MIN_STRAIGHT_WIN:
        return {"type": "home", "label": f"برد {home_name}", "prob": ph, "reasons": reasons,
                "converted": False}
    if pa > ph and pa >= MIN_STRAIGHT_WIN:
        return {"type": "away", "label": f"برد {away_name}", "prob": pa, "reasons": reasons,
                "converted": False}

    if ph >= pa:
        fav_name, fav_p, dc_type, dc_p = home_name, ph, "dc_home", ph + pd
    else:
        fav_name, fav_p, dc_type, dc_p = away_name, pa, "dc_away", pa + pd
    reasons.append(
        f"برد مستقیم {fav_name} فقط {pct(fav_p)} اطمینان داشت (زیر آستانهٔ ۶۵٪)؛ طبق قاعدهٔ مدل "
        f"به «برد یا تساوی» تبدیل شد."
    )
    pick = {"type": dc_type, "label": f"برد یا تساوی {fav_name}", "prob": dc_p,
            "reasons": reasons, "converted": True}
    if dc_p < MIN_DC:
        candidates = [
            ("over", "بالای ۲٫۵ گل", final["over"]),
            ("under", "زیر ۲٫۵ گل", final["under"]),
            ("btts_yes", "گل هر دو تیم: بله", final["bttsYes"]),
            ("btts_no", "گل هر دو تیم: نه", final["bttsNo"]),
        ]
        t, lab, p = max(candidates, key=lambda c: c[2])
        if p > dc_p:
            reasons.append(
                f"حتی «برد یا تساوی» هم زیر ۵۵٪ بود؛ امن‌ترین بازار بازی ({lab} {pct(p)}) انتخاب شد."
            )
            pick = {"type": t, "label": lab, "prob": p, "reasons": reasons, "converted": True}
    return pick


def make_analysis(home_fa: str, away_fa: str, hp: dict, ap: dict, market: dict,
                  pick: dict, final: dict) -> str:
    sentences = []
    if hp["gp"] and ap["gp"]:
        s1 = (f"{home_fa} با {fa(hp['pts'])} امتیاز از {fa(hp['gp'])} بازی (رتبهٔ {fa(hp['rank'])}، "
              f"{fa(hp['gf'])} گل زده و {fa(hp['ga'])} خورده) میزبان {away_fa} "
              f"({fa(ap['pts'])} امتیاز، رتبهٔ {fa(ap['rank'])}) است")
        if hp["form"] or ap["form"]:
            s1 += f"؛ فرم پنج بازی اخیر: {home_fa} {hp['form'] or '—'} و {away_fa} {ap['form'] or '—'}"
        sentences.append(s1 + ".")
    elif hp["form"] or ap["form"]:
        sentences.append(f"فرم پنج بازی اخیر: {home_fa} {hp['form'] or '—'} و {away_fa} {ap['form'] or '—'}.")

    if market and market.get("moneyline"):
        m = market["moneyline"]
        sentences.append(
            f"شاخص بازار شانس برد خانگی، تساوی و برد مهمان را {pct(m['home'])}، "
            f"{pct(m['draw'])} و {pct(m['away'])} می‌بیند؛ عدد نهایی با ترکیب ۶۰٪ مدل + ۴۰٪ بازار به دست آمده."
        )
    else:
        sentences.append("برای این بازی شاخص بازار موجود نبود؛ پیش‌بینی فقط بر پایهٔ مدل آماری است.")

    sentences.append(
        f"انتخاب اصلی مدل: «{pick['label']}» با اطمینان {pct(pick['prob'])}."
    )
    return " ".join(sentences)


def prediction_line(league_fa: str, pick: dict, score: dict, final: dict) -> str:
    over_txt = "بالای ۲٫۵ گل" if final["over"] >= 0.5 else "زیر ۲٫۵ گل"
    btts_txt = "بله" if final["bttsYes"] >= 0.5 else "نه"
    return (f"{league_fa} • {pick['label']} {pct(pick['prob'])} • نتیجه "
            f"{fa(score['home'])}-{fa(score['away'])} • {over_txt} • گل هر دو: {btts_txt}")


def build_prediction(game: dict, table: dict, avg: float) -> dict:
    """Build the full prediction snapshot for one match."""
    home_fa = team_fa(game["home"]["name"])
    away_fa = team_fa(game["away"]["name"])
    hp = team_profile(game["home"]["id"], table, avg, game["home"]["form"])
    ap = team_profile(game["away"]["id"], table, avg, game["away"]["form"])
    market = game.get("odds") or {"moneyline": None, "total": None, "provider": None}

    model = run_model(hp, ap, avg, market)
    final, market_probs, basis = blend_with_market(model, market)
    pick = choose_pick(final, home_fa, away_fa)
    score = model["score"]

    pred = {
        "homeFa": home_fa,
        "awayFa": away_fa,
        "homeName": game["home"]["name"],
        "awayName": game["away"]["name"],
        "homeId": game["home"]["id"],
        "awayId": game["away"]["id"],
        "homeLogo": game["home"]["logo"] or local_logo_path(game["home"]["id"]),
        "awayLogo": game["away"]["logo"] or local_logo_path(game["away"]["id"]),
        "title": f"{home_fa} – {away_fa}",
        "pick": {
            "type": pick["type"],
            "label": pick["label"],
            "prob": round(pick["prob"], 4),
            "confidence": int(round(pick["prob"] * 100)),
            "converted": pick["converted"],
            "reason": " ".join(pick["reasons"]),
        },
        "score": score,
        "probs": {k: round(final[k], 4) for k in ("home", "draw", "away")},
        "modelProbs": {k: round(model[k], 4) for k in ("home", "draw", "away")},
        "marketProbs": ({k: round(v, 4) for k, v in market_probs.items()} if market_probs else None),
        "overUnder": {
            "line": 2.5,
            "over": round(final["over"], 4),
            "under": round(final["under"], 4),
            "pick": "بالای ۲٫۵ گل" if final["over"] >= 0.5 else "زیر ۲٫۵ گل",
        },
        "btts": {
            "yes": round(final["bttsYes"], 4),
            "no": round(final["bttsNo"], 4),
            "pick": "بله" if final["bttsYes"] >= 0.5 else "نه",
        },
        "expectedGoals": {"home": round(model["lamHome"], 2), "away": round(model["lamAway"], 2)},
        "form": {"home": hp["form"], "away": ap["form"]},
        "standings": {
            "home": {k: hp[k] for k in ("rank", "pts", "gp", "gf", "ga", "w", "d", "l")},
            "away": {k: ap[k] for k in ("rank", "pts", "gp", "gf", "ga", "w", "d", "l")},
        },
        "basis": basis,   # "market" (60/40) | "model_only"
        "marketTotalLine": (market.get("total") or {}).get("line"),
        "line": prediction_line(game["leagueFa"], pick, score, final),
        "analysis": make_analysis(home_fa, away_fa, hp, ap, market, pick, final),
        "leagueId": game["leagueId"],
        "leagueFa": game["leagueFa"],
    }
    return pred


# --------------------------------------------------------------------------- #
# scoring finished matches
# --------------------------------------------------------------------------- #
def pick_hit(pick_type: str, hg: int, ag: int) -> bool:
    total = hg + ag
    if pick_type == "home":
        return hg > ag
    if pick_type == "away":
        return ag > hg
    if pick_type == "draw":
        return hg == ag
    if pick_type == "dc_home":
        return hg >= ag
    if pick_type == "dc_away":
        return ag >= hg
    if pick_type == "over":
        return total >= 3
    if pick_type == "under":
        return total <= 2
    if pick_type == "btts_yes":
        return hg >= 1 and ag >= 1
    if pick_type == "btts_no":
        return hg == 0 or ag == 0
    return False


def sign_result(hg: int, ag: int) -> str:
    if hg > ag:
        return "home"
    if hg < ag:
        return "away"
    return "draw"


def evaluate_entry(entry: dict, hg: int, ag: int) -> dict:
    pred = entry["pred"]
    pred_sign = sign_result(pred["score"]["home"], pred["score"]["away"])
    actual_sign = sign_result(hg, ag)
    return {
        "homeScore": hg,
        "awayScore": ag,
        "outcomeHit": pred_sign == actual_sign,
        "pickHit": pick_hit(pred["pick"]["type"], hg, ag),
        "exactHit": pred["score"]["home"] == hg and pred["score"]["away"] == ag,
        "evaluatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def adjust_entry_for_backtest(table_entry: dict, scored: int, conceded: int) -> dict:
    """Make the standings row describe the state *before* this match."""
    e = dict(table_entry)
    e["gp"] = max(0.0, e["gp"] - 1)
    e["gf"] = max(0.0, e["gf"] - scored)
    e["ga"] = max(0.0, e["ga"] - conceded)
    if scored > conceded:
        e["w"] = max(0.0, e["w"] - 1)
        e["pts"] = max(0.0, e["pts"] - 3)
    elif scored == conceded:
        e["d"] = max(0.0, e["d"] - 1)
        e["pts"] = max(0.0, e["pts"] - 1)
    else:
        e["l"] = max(0.0, e["l"] - 1)
    return e


# --------------------------------------------------------------------------- #
# history helpers
# --------------------------------------------------------------------------- #
def load_history():
    if HISTORY_FILE.exists():
        try:
            j = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(j.get("entries"), dict):
                return j
        except Exception:
            pass
    return {"version": 1, "entries": {}}


def write_if_changed(path: Path, payload):
    text = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return True


def summarize(entries: list) -> dict | None:
    n = len(entries)
    if n == 0:
        return None
    oh = sum(1 for e in entries if e["eval"]["outcomeHit"])
    ph = sum(1 for e in entries if e["eval"]["pickHit"])
    eh = sum(1 for e in entries if e["eval"]["exactHit"])
    return {
        "total": n,
        "outcome": {"hits": oh, "total": n, "share": int(round(100 * oh / n))},
        "pick": {"hits": ph, "total": n, "share": int(round(100 * ph / n))},
        "exact": {"hits": eh, "total": n, "share": int(round(100 * eh / n))},
    }


# --------------------------------------------------------------------------- #
# display builders
# --------------------------------------------------------------------------- #
def match_time_fa(game_dt: datetime) -> str:
    return fa(game_dt.strftime("%H:%M"))


def display_match(entry: dict) -> dict:
    pred = entry["pred"]
    kick = datetime.fromisoformat(entry["kickoff"].replace("Z", "+00:00")).astimezone(TEHRAN)
    return {
        "id": entry["id"],
        "title": pred["title"],
        "leagueId": pred["leagueId"],
        "leagueFa": pred["leagueFa"],
        "time": match_time_fa(kick),
        "timeISO": entry["kickoff"],
        "dateKey": entry["dateKey"],
        "coins": [pred["homeLogo"], pred["awayLogo"]],
        "home": {"id": pred["homeId"], "name": pred["homeFa"], "logo": pred["homeLogo"]},
        "away": {"id": pred["awayId"], "name": pred["awayFa"], "logo": pred["awayLogo"]},
        "pick": pred["pick"],
        "score": pred["score"],
        "probs": pred["probs"],
        "modelProbs": pred["modelProbs"],
        "marketProbs": pred["marketProbs"],
        "overUnder": pred["overUnder"],
        "btts": pred["btts"],
        "expectedGoals": pred["expectedGoals"],
        "form": pred["form"],
        "standings": pred["standings"],
        "basis": pred["basis"],
        "marketTotalLine": pred.get("marketTotalLine"),
        "line": pred["line"],
        "analysis": pred["analysis"],
        "kind": entry.get("kind", "live"),
        "done": False,
    }


def display_result(entry: dict) -> dict:
    pred = entry["pred"]
    ev = entry["eval"]
    kick = datetime.fromisoformat(entry["kickoff"].replace("Z", "+00:00")).astimezone(TEHRAN)
    return {
        "id": entry["id"],
        "title": pred["title"],
        "leagueId": pred["leagueId"],
        "leagueFa": pred["leagueFa"],
        "time": match_time_fa(kick),
        "timeISO": entry["kickoff"],
        "dateKey": entry["dateKey"],
        "coins": [pred["homeLogo"], pred["awayLogo"]],
        "pick": pred["pick"],
        "predScore": pred["score"],
        "finalScore": {"home": ev["homeScore"], "away": ev["awayScore"]},
        "eval": {"outcomeHit": ev["outcomeHit"], "pickHit": ev["pickHit"], "exactHit": ev["exactHit"]},
        "basis": pred.get("basis"),
        "analysis": pred.get("analysis"),
        "kind": entry.get("kind", "live"),
    }


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    started = time.time()
    now_utc = datetime.now(timezone.utc)
    now_teh = now_utc.astimezone(TEHRAN)
    today_teh = now_teh.date()
    yesterday_teh = today_teh - timedelta(days=1)

    # ----- 1) fetch standings ---------------------------------------------
    standings, averages, fetch_errors = {}, {}, []
    for lg in LEAGUES:
        try:
            standings[lg["id"]] = fetch_standings(lg["id"])
            averages[lg["id"]] = league_average(standings[lg["id"]])
        except Exception as exc:  # keep going with the other leagues
            fetch_errors.append(f"standings:{lg['id']}:{exc}")
            standings[lg["id"]] = {}
            averages[lg["id"]] = 1.35

    # ----- 2) fetch scoreboards (UTC dates covering the Tehran window) ----
    utc_start = today_teh - timedelta(days=2)
    utc_end = today_teh + timedelta(days=WINDOW_FUTURE_DAYS + 1)
    dates = []
    d = utc_start
    while d <= utc_end:
        dates.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)

    games = {}
    ok_requests = 0
    for lg in LEAGUES:
        for ds in dates:
            url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{lg['id']}/scoreboard?dates={ds}"
            try:
                j = fetch_json(url)
                ok_requests += 1
            except Exception as exc:
                fetch_errors.append(f"scoreboard:{lg['id']}:{ds}:{exc}")
                continue
            for ev in j.get("events") or []:
                g = normalize_event(ev, lg["id"])
                if g:
                    games[g["id"]] = g

    if ok_requests == 0:
        print("FATAL: no upstream data request succeeded — keeping previous data untouched.", file=sys.stderr)
        sys.exit(1)

    for g in games.values():
        g["dateTehran"] = g["kickoffTehran"].date()
        g["dateKey"] = g["dateTehran"].isoformat()

    # ----- 3) history bookkeeping -----------------------------------------
    hist = sanitize_history(load_history())
    entries: dict = hist["entries"]

    # 3a) backtest for yesterday's finished matches we have no entry for
    backtest_count = 0
    for g in games.values():
        if g["completed"] and g["dateTehran"] == yesterday_teh and g["id"] not in entries:
            try:
                hg, ag = int(g["home"]["score"]), int(g["away"]["score"])
            except (TypeError, ValueError):
                continue
            table = standings.get(g["leagueId"], {})
            avg = averages.get(g["leagueId"], 1.35)
            # standings describe "after the match" -> roll this match back for a leak-free view
            adj_table = dict(table)
            for side, scored, conceded in ((g["home"], hg, ag), (g["away"], ag, hg)):
                t = table.get(side["id"])
                if t:
                    adj_table[side["id"]] = adjust_entry_for_backtest(t, scored, conceded)
            g_bt = dict(g)
            g_bt["odds"] = {"moneyline": None, "total": None, "provider": None}
            g_bt["home"] = dict(g["home"], form=(g["home"]["form"] or "")[1:])
            g_bt["away"] = dict(g["away"], form=(g["away"]["form"] or "")[1:])
            pred = build_prediction(g_bt, adj_table, avg)
            entry = {
                "id": g["id"],
                "dateKey": g["dateKey"],
                "kickoff": g["kickoff"],
                "leagueId": g["leagueId"],
                "recordedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "kind": "backtest",
                "pred": pred,
                "eval": evaluate_entry({"pred": pred}, hg, ag),
            }
            entries[g["id"]] = entry
            backtest_count += 1

    # 3b) evaluate any finished match that has an entry
    for g in games.values():
        if not g["completed"]:
            continue
        entry = entries.get(g["id"])
        if not entry or entry.get("eval"):
            continue
        try:
            hg, ag = int(g["home"]["score"]), int(g["away"]["score"])
        except (TypeError, ValueError):
            continue
        if entry["pred"]["homeId"] != g["home"]["id"]:
            # upstream swapped home/away — skip rather than mis-score
            continue
        entry["eval"] = evaluate_entry(entry, hg, ag)

    # 3c) record predictions for upcoming matches (frozen at first sight)
    new_live = 0
    for g in games.values():
        if g["completed"] or g["state"] == "in":
            continue
        if g["id"] in entries:
            continue
        if not (today_teh <= g["dateTehran"] <= today_teh + timedelta(days=WINDOW_FUTURE_DAYS)):
            continue
        if g["kickoffTehran"] <= now_teh:
            continue  # already kicked off
        pred = build_prediction(g, standings.get(g["leagueId"], {}), averages.get(g["leagueId"], 1.35))
        entries[g["id"]] = {
            "id": g["id"],
            "dateKey": g["dateKey"],
            "kickoff": g["kickoff"],
            "leagueId": g["leagueId"],
            "recordedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "kind": "live",
            "pred": pred,
        }
        new_live += 1

    # 3d) prune very old entries
    cutoff = (today_teh - timedelta(days=HISTORY_KEEP_DAYS)).isoformat()
    entries = {k: v for k, v in entries.items() if v.get("dateKey", "9999") >= cutoff}
    hist["entries"] = entries
    hist["updatedAt"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    # ----- 4) build the payload -------------------------------------------
    upcoming_entries = [e for e in entries.values()
                        if "eval" not in e and e["dateKey"] >= today_teh.isoformat()
                        and e["id"] in games and not games[e["id"]]["completed"]
                        and games[e["id"]]["state"] != "in"]
    upcoming_entries.sort(key=lambda e: e["kickoff"])

    days = []
    for offset in range(0, WINDOW_FUTURE_DAYS + 1):
        dday = today_teh + timedelta(days=offset)
        key = dday.isoformat()
        day_entries = [e for e in upcoming_entries if e["dateKey"] == key]
        if not day_entries:
            continue
        days.append({
            "key": key,
            "label": day_label(dday, today_teh),
            "weekday": weekday_fa(dday),
            "dateFa": date_fa(dday),
            "matches": [display_match(e) for e in day_entries],
        })

    total_matches = sum(len(d["matches"]) for d in days)

    # ---- mix: top 3 distinct matches by pick probability -----------------
    all_matches = [m for d in days for m in d["matches"]]
    ranked = sorted(all_matches, key=lambda m: (-m["pick"]["prob"], m["timeISO"]))
    mix_legs = ranked[:MIX_MAX_LEGS]
    day_by_key = {d["key"]: d for d in days}
    mix = []
    for m in mix_legs:
        day = day_by_key[m["dateKey"]]
        mix.append({
            "id": m["id"],
            "gameId": m["id"],
            "pick": m["pick"]["label"],
            "confidence": m["pick"]["confidence"],
            "prob": m["pick"]["prob"],
            "line": f"{m['title']} • {day['label']} {m['time']}",
            "coins": m["coins"],
            "leagueFa": m["leagueFa"],
            "leagueId": m["leagueId"],
        })
    combined = 1.0
    for leg in mix:
        combined *= leg["prob"]
    mix_meta = {
        "maxLegs": MIX_MAX_LEGS,
        "target": int(MIX_TARGET * 100),
        "combined": round(combined, 4) if mix else None,
        "meetsTarget": bool(mix) and all(leg["prob"] >= MIX_TARGET for leg in mix) and len(mix) <= MIX_MAX_LEGS,
        "legsBelowTarget": sum(1 for leg in mix if leg["prob"] < MIX_TARGET),
    }

    # ---- records ---------------------------------------------------------
    y_key = yesterday_teh.isoformat()
    y_entries = [e for e in entries.values() if e.get("eval") and e.get("dateKey") == y_key]
    y_entries.sort(key=lambda e: e["kickoff"])
    rec = summarize(y_entries)
    record = None
    if rec:
        record = {
            "label": "دیروز",
            "dateKey": y_key,
            "dateFa": date_fa(yesterday_teh),
            "backtest": all(e.get("kind") == "backtest" for e in y_entries),
            **rec,
        }
    yesterday_payload = None
    if y_entries:
        yesterday_payload = {
            "key": y_key,
            "label": "دیروز",
            "dateFa": date_fa(yesterday_teh),
            "weekday": weekday_fa(yesterday_teh),
            "matches": [display_result(e) for e in y_entries],
        }

    week_entries = [e for e in entries.values() if e.get("eval")
                    and (today_teh - timedelta(days=7)).isoformat() <= e.get("dateKey", "") <= y_key]
    all_eval_entries = [e for e in entries.values() if e.get("eval")]
    rec7 = summarize(week_entries)
    rec_all = summarize(all_eval_entries)

    payload = {
        "meta": {
            "readAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "readAtTehran": now_teh.strftime("%Y-%m-%d %H:%M"),
            "todayKey": today_teh.isoformat(),
            "todayFa": date_fa(today_teh),
            "todayWeekday": weekday_fa(today_teh),
            "modelVersion": MODEL_VERSION,
            "source": PUBLIC_DATA_SOURCE,
            "newLive": new_live,
            "backtested": backtest_count,
            "fetchErrors": fetch_errors[:20],
            "windowDays": WINDOW_FUTURE_DAYS,
        },
        "total": total_matches,
        "days": days,
        "mix": mix,
        "mixMeta": mix_meta,
        "record": record,
        "record7": ({"label": "۷ روز اخیر", **rec7} if rec7 else None),
        "recordAll": ({"label": "کل", **rec_all} if rec_all else None),
        "yesterday": yesterday_payload,
        "noGames": total_matches == 0,
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    changed_hist = write_if_changed(HISTORY_FILE, hist)
    changed_pred = write_if_changed(PREDICTIONS_FILE, payload)
    print(f"[football-pulse] {now_teh.strftime('%Y-%m-%d %H:%M')} Tehran | "
          f"leagues={len(LEAGUES)} requests_ok={ok_requests} games={len(games)} | "
          f"days={len(days)} matches={total_matches} | new_live={new_live} backtest={backtest_count} | "
          f"mix_combined={mix_meta['combined']} | record_yesterday="
          f"{(record['pick']['share'] if record else None)} | "
          f"history_changed={changed_hist} predictions_changed={changed_pred} | "
          f"errors={len(fetch_errors)} | {time.time() - started:.1f}s")
    if fetch_errors:
        print("  fetch errors (first 5): " + " | ".join(fetch_errors[:5]), file=sys.stderr)


if __name__ == "__main__":
    main()
