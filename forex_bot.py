"""
Forex Price-Action Signal Bot — v32.1 (hotfix pack)
Уся історія FIX 22-76 лишається чинною. Нове:
FIX 77: щоденний звіт не втрачається на межі 20:00; тижневий звіт (Нд 20:00)
        надсилається поза торговим вікном (force); службові повідомлення force=True.
FIX 78: PNG-карта: напівпрозорість зон ручним змішуванням (RGB ігнорує альфу),
        висота 960 px без обрізання підвалу, підписи зон у правій колонці,
        зони обмежені межами графіка.
FIX 79: новини: при збої/429 повертається старий кеш + backoff 15 хв;
        назви подій у Telegram через html.escape().
FIX 80: «Імпульс підходу»: нульовий Volume Yahoo FX = чесно «н/д», без фейкового +1.
FIX 81: драбина НЕ перебудовується посеред активної серії (заморозка до завершення).
FIX 82: atr_value у журналі реальний; RSI за Wilder; score <= MAX_SCORE;
        ATR-ratio на карті = compute_atr_ratio (як у CSV).
FIX 83: авто-чистка ключів news_* у стані (старші 7 днів).
FIX 84: перевірка конфігу на старті (токен-заглушка, RUN_MODE).
FIX 85: GitHub sync: Bearer-заголовок; пропуск файлів > 1 МБ.
"""
import base64
import csv
import hashlib
import html
import json
import math
import os
import time
import uuid
from datetime import datetime, time as dtime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf
import requests

try:
    from PIL import Image, ImageDraw, ImageFont
    PIL_OK = True
except Exception:
    PIL_OK = False

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "PASTE_YOUR_TOKEN_HERE")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "PASTE_YOUR_CHAT_ID_HERE")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "torium-art/forex-signal-bot")

PAIRS = [
    "AUDCAD=X", "AUDCHF=X", "AUDUSD=X", "AUDJPY=X",
    "CADCHF=X", "CADJPY=X", "CHFJPY=X",
    "EURAUD=X", "EURCAD=X", "EURCHF=X", "EURGBP=X", "EURJPY=X", "EURUSD=X",
    "GBPAUD=X", "GBPCAD=X", "GBPCHF=X", "GBPJPY=X", "GBPUSD=X",
    "USDCAD=X", "USDCHF=X", "USDJPY=X",
]

TZ = ZoneInfo("Europe/Kyiv")
WORK_START = dtime(10, 0)
WORK_END = dtime(20, 0)

RUN_MODE = os.environ.get("RUN_MODE", "once")
CHECK_INTERVAL_SEC = int(os.environ.get("CHECK_INTERVAL_SEC", "120"))
BETWEEN_PAIRS_SLEEP_SEC = 1.0
OUT_OF_WINDOW_SLEEP_SEC = 600
SLEEP_PENDING_SEC = 120
MAX_SIGNALS_PER_RUN = 2

TREND_EMA_PERIOD = 200
STRUCTURE_LOOKBACK = 24
CONSOLIDATION_LOOKBACK = 48
REQUIRE_GLOBAL_AGREEMENT = True
GLOBAL_DIST_ATR = 1.0
EFFICIENCY_MIN = 0.15
NET_MOVE_ATR_MIN = 2.0

IMPULSE_CONFIRM_LOOKBACK = 8
IMPULSE_CONFIRM_REF = 24

POC_ZONES = 30
TOLERANCE_PCT = 0.00015
IMPULSE_LOOKBACK_5M = 150
PROFILE_LOOKBACK_5M = 200
VALLEY_FRACTION = 0.15
MAX_ZONE_WIDTH_ATR = 1.5
MIN_ZONE_TOUCHES = 4

MIN_PULLBACK_FRACTION = 0.10
MIN_LADDER_ZONES = 3

DWELL_LOOKBACK = 12
DWELL_MAX_CLOSES = 6

SIGNAL_COOLDOWN_MIN = 3
BREAKOUT_RANGE_MULT = 1.8
BREAKOUT_LOOKBACK = 20

LEVEL_REPEAT_MIN = 120
MAX_L1_PER_HOUR = 4

LEVEL_EXPIRY_BASE_MIN = 5
LEVEL_EXPIRY_MID_MIN = 15
LEVEL_EXPIRY_POC_MIN = 15

L2_TIMEOUT_MIN = 15
L3_WAIT_MIN = 35
FREEZE_MIN = 40

MIN_POC_STRENGTH = 0.10

MIN_DAILY_CANDLES = 60
MIN_LEVEL_DISTANCE_PIPS = 10
L2_POSITION_MIN = 0.30
L2_POSITION_MAX = 0.70
MIN_TWO_SIDED_TOUCHES = 2
MIN_ZONE_WIDTH_ATR = 0.30
MIN_CANDLES_IN_ZONE = 3

TREND_CACHE_MIN = 10

OUTCOME_BACKOFF = [30, 60, 120, 300, 300]
OUTCOME_GRACE_SEC = 90
STALE_M5_SEC = 690
STALE_M30_SEC = 3900
TRAJ_EARLY_SEC = 60
TRAJ_LATE_SEC = 600
TRAJ_MAX_ATTEMPTS = 3
PRICE_BAND = 0.05

GITHUB_PUSH_INTERVAL_SEC = 3600
GITHUB_PUSH_FILES = ["signals_journal.csv", "outcomes_journal.csv", "trajectory_journal.csv"]
GITHUB_MAX_BYTES = 1_000_000

DIV = "┈" * 22
MAX_SCORE = 150
DIRECTION = {"BUY": ("🟢", "▲", "BUY (CALL)"), "SELL": ("🔴", "▼", "SELL (PUT)")}
STRENGTH = {"vweak": ("🔴", "ДУЖЕ СЛАБКИЙ"), "weak": ("🟠", "СЛАБКИЙ"),
            "medium": ("🟡", "ПОМІРНИЙ"), "strong": ("🟢", "СИЛЬНИЙ")}
ICON = {k: v[0] for k, v in STRENGTH.items()}
SCALE = {"zone": 20.0, "trend": 1.0, "pullback": 1.0}

NEWS_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
NEWS_CACHE_TTL_HOURS = 4
NEWS_RETRY_BACKOFF_SEC = 900
NEWS_BEFORE_MIN = 25
NEWS_AFTER_MIN = 20
WATCHED_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF"}
MEDIUM_BLOCK_KEYWORDS = [
    "claims", "crude oil", "natural gas", "monetary policy", "interest rate",
    "cpi", "ppi", "gdp", "retail", "pmi", "nonfarm", "fomc",
    "trade balance", "consumer price", "unemployment",
]
NEWS_MAX_AGE_HOURS = 6

SCAN_LOG = []
SCAN_STALE = []
_TREND_CACHE = {}
_SLEEP_PRINT_TS = 0.0
_WAS_ASLEEP = True
_NEWS_NEXT_RETRY_TS = 0.0

TRAJECTORY_POINTS = [2, 4, 6, 8, 10, 12, 14]
DAILY_REPORT_HOUR = 19
DAILY_REPORT_MINUTE = 55
WEEKLY_REPORT_DAY = 6
WEEKLY_REPORT_HOUR = 20

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "last_signals.json")
JOURNAL_FILE = os.path.join(BASE_DIR, "signals_journal.csv")
OUTCOMES_FILE = os.path.join(BASE_DIR, "outcomes_journal.csv")
TRAJECTORY_FILE = os.path.join(BASE_DIR, "trajectory_journal.csv")
NEWS_CACHE_FILE = os.path.join(BASE_DIR, "ff_calendar_cache.json")

JOURNAL_FIELDS = ["ts", "pair", "direction", "level", "zone_lo", "zone_hi",
                  "entry_price", "expiry_min", "score", "strength_pct", "er",
                  "trend_source", "sent", "reason",
                  "atr_value", "atr_ratio", "strength_bucket",
                  "hour_utc", "day_of_week", "is_cpi_day",
                  "signal_id", "series_id", "sent_epoch", "message_id"]
OUTCOME_FIELDS = ["ts", "pair", "direction", "entry_price", "exit_price", "result",
                  "strength_pct", "atr_ratio",
                  "outcome_id", "signal_id", "series_id", "level",
                  "expiry_ts", "expected_bar_open_ts", "bar_close_ts",
                  "source", "sample_lag_sec", "reason"]
TRAJECTORY_FIELDS = ["signal_ts", "pair", "direction", "entry_price",
                     "strength_pct", "atr_ratio", "strength_bucket",
                     "hour_utc", "day_of_week", "is_cpi_day", "signal_id",
                     "p2m", "p4m", "p6m", "p8m", "p10m", "p12m", "p14m",
                     "res2m", "res4m", "res6m", "res8m", "res10m", "res12m", "res14m",
                     "lag_max_sec"]


# ============================================================
# БАЗА: час, стан, файли, конфіг
# ============================================================
def in_trading_window() -> bool:
    now_dt = datetime.now(TZ)
    if now_dt.weekday() >= 5:
        return False
    return WORK_START <= now_dt.time() <= WORK_END


def config_sanity() -> None:
    """FIX 84: гучна перевірка конфігурації на старті."""
    problems = []
    if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == "PASTE_YOUR_TOKEN_HERE":
        problems.append("TELEGRAM_BOT_TOKEN не заданий")
    if not TELEGRAM_CHAT_ID or TELEGRAM_CHAT_ID == "PASTE_YOUR_CHAT_ID_HERE":
        problems.append("TELEGRAM_CHAT_ID не заданий")
    if RUN_MODE != "loop":
        problems.append(f"RUN_MODE={RUN_MODE} (для 24/7 потрібно loop)")
    if problems:
        print("[КОНФІГ] УВАГА: " + "; ".join(problems))
    else:
        print("[КОНФІГ] OK")


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_state(state: dict) -> None:
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)


def cleanup_state(state: dict) -> None:
    """FIX 83: чистка ключів news_* старших за 7 днів."""
    now = time.time()
    for k in list(state.keys()):
        if not k.startswith("news_"):
            continue
        v = state[k]
        if v is True:
            state[k] = now - 6 * 86400
        elif isinstance(v, (int, float)) and now - v > 7 * 86400:
            state.pop(k, None)


def ensure_csv_columns(path: str, fields: list) -> None:
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            header = f.readline().strip().split(",")
        missing = [c for c in fields if c not in header]
        if not missing:
            return
        with open(path, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        tmp = path + ".mig.tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, restval="")
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, "") for k in fields})
        os.replace(tmp, path)
        print(f"[v31] міграція журналу {os.path.basename(path)}: +{missing}")
    except Exception as e:
        print(f"[v31] міграція {path} не вдалась: {e}")


# ============================================================
# Валідатор даних і свіжість
# ============================================================
def validate_frame(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "empty"
    if not isinstance(df.index, pd.DatetimeIndex):
        return "bad index"
    if df.index.tz is None:
        return "naive tz"
    if not df.index.is_monotonic_increasing:
        return "non-monotonic"
    if df.index.duplicated().any():
        return "duplicates"
    if df.index[-1] > datetime.now(timezone.utc) + timedelta(minutes=5):
        return "future bar"
    for col in ("Open", "High", "Low", "Close"):
        if col not in df.columns:
            return f"no {col}"
        if not np.isfinite(df[col].to_numpy()).all():
            return f"nonfinite {col}"
    if not (df["High"] >= df["Low"]).all():
        return "high<low"
    body_max = df[["Open", "Close"]].max(axis=1)
    body_min = df[["Open", "Close"]].min(axis=1)
    if not (df["High"] >= body_max - 1e-12).all():
        return "envelope high"
    if not (df["Low"] <= body_min + 1e-12).all():
        return "envelope low"
    return ""


def bar_age_sec(df: pd.DataFrame) -> float:
    return time.time() - df.index[-1].timestamp()


def fetch_candles(pair: str, interval: str, period: str) -> pd.DataFrame:
    df = yf.download(pair, interval=interval, period=period,
                     progress=False, auto_adjust=False)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()


def sane_price(p, entry=None, band: float = PRICE_BAND) -> bool:
    try:
        p = float(p)
    except Exception:
        return False
    if not math.isfinite(p) or p <= 0:
        return False
    if entry and abs(p - entry) / entry > band:
        return False
    return True


def fetch_fast_price(pair: str):
    try:
        fi = yf.Ticker(pair).fast_info
        return float(fi.get("lastPrice", fi.get("last_price", 0)))
    except Exception:
        return None


# ============================================================
# АТР / тренд / профіль
# ============================================================
def compute_atr(df: pd.DataFrame, period: int = 14) -> float:
    if len(df) < period:
        return 0.0
    high = df["High"].tail(period)
    low = df["Low"].tail(period)
    close = df["Close"].tail(period)
    tr = pd.concat([high - low, (high - close.shift(1)).abs(),
                    (low - close.shift(1)).abs()], axis=1).max(axis=1)
    return float(tr.mean())


def compute_atr_ratio(df: pd.DataFrame, period: int = 14, avg_period: int = 20) -> float:
    if len(df) < period + avg_period:
        return 1.0
    tr = pd.concat([df["High"] - df["Low"],
                    (df["High"] - df["Close"].shift(1)).abs(),
                    (df["Low"] - df["Close"].shift(1)).abs()], axis=1).max(axis=1)
    atr_series = tr.rolling(period).mean()
    current_atr = float(atr_series.iloc[-1])
    avg_atr = float(atr_series.tail(avg_period).mean())
    return current_atr / avg_atr if avg_atr > 0 else 1.0


def classify_strength(strength: float) -> str:
    if strength < 0.05:
        return "weak"
    elif strength < 0.20:
        return "medium"
    return "strong"


def is_cpi_day_at(news_events, now_dt: datetime) -> bool:
    today = now_dt.strftime("%Y-%m-%d")
    for ev in news_events:
        if ev.get("currency") != "USD" or "CPI" not in ev.get("title", ""):
            continue
        if ev.get("time") and ev["time"].strftime("%Y-%m-%d") == today:
            return True
    return False


def trend_by_structure(df: pd.DataFrame, lookback: int):
    if len(df) < lookback:
        return None
    window = df.tail(lookback)
    half = lookback // 2
    first_half, second_half = window.iloc[:half], window.iloc[half:]
    fh, fl = first_half["High"].max(), first_half["Low"].min()
    sh, sl = second_half["High"].max(), second_half["Low"].min()
    if sh > fh and sl > fl:
        return "BUY"
    if sh < fh and sl < fl:
        return "SELL"
    return None


def efficiency_ratio(closes: pd.Series, lookback: int) -> float:
    if len(closes) < lookback + 1:
        return 0.0
    w = closes.tail(lookback + 1)
    volatility = w.diff().abs().sum()
    return abs(w.iloc[-1] - w.iloc[0]) / volatility if volatility > 0 else 0.0


def recent_impulse_confirms(df: pd.DataFrame, trend: str) -> tuple:
    if len(df) < IMPULSE_CONFIRM_REF:
        return False, "мало даних"
    window = df.tail(IMPULSE_CONFIRM_REF)
    recent = df.tail(IMPULSE_CONFIRM_LOOKBACK)
    net = recent["Close"].iloc[-1] - recent["Close"].iloc[0]
    if trend == "BUY":
        if net <= 0:
            return False, "нетто-рух вниз"
        if recent["High"].max() < window["High"].max() - 1e-6:
            return False, "не оновили максимум"
        return True, "ok"
    if net >= 0:
        return False, "нетто-рух вгору"
    if recent["Low"].min() > window["Low"].min() + 1e-6:
        return False, "не оновили мінімум"
    return True, "ok"


def analyze_trend_30m(df: pd.DataFrame):
    if len(df) < CONSOLIDATION_LOOKBACK + 1:
        return None, "мало даних 30m", 0.0
    atr = compute_atr(df, 14)
    if atr <= 0:
        return None, "atr=0", 0.0
    er = efficiency_ratio(df["Close"], CONSOLIDATION_LOOKBACK)
    w48 = df.tail(CONSOLIDATION_LOOKBACK)
    net48 = w48["Close"].iloc[-1] - w48["Close"].iloc[0]
    if er < EFFICIENCY_MIN or abs(net48) < NET_MOVE_ATR_MIN * atr:
        return None, f"консолідація (er={er:.2f})", er
    trend, source = None, None
    w24 = df.tail(STRUCTURE_LOOKBACK)
    net24 = w24["Close"].iloc[-1] - w24["Close"].iloc[0]
    s24 = trend_by_structure(df, STRUCTURE_LOOKBACK)
    if s24 is not None and s24 == ("BUY" if net24 > 0 else "SELL"):
        trend, source = s24, "structure24"
    if trend is None:
        s48 = trend_by_structure(df, CONSOLIDATION_LOOKBACK)
        if s48 is not None and s48 == ("BUY" if net48 > 0 else "SELL"):
            trend, source = s48, "structure48"
    ema_series = df["Close"].ewm(span=TREND_EMA_PERIOD, adjust=False).mean()
    ema_dir = "BUY" if df["Close"].iloc[-1] > ema_series.iloc[-1] else "SELL"
    dist = abs(df["Close"].iloc[-1] - ema_series.iloc[-1])
    global_readable = len(df) >= TREND_EMA_PERIOD and dist >= GLOBAL_DIST_ATR * atr
    if trend is None and global_readable:
        trend, source = ema_dir, "ema200"
    if trend is None:
        return None, "немає чіткого тренда", er
    if REQUIRE_GLOBAL_AGREEMENT and global_readable and trend != ema_dir:
        return None, f"неузгодженість: {source} vs EMA200", er
    ok, why = recent_impulse_confirms(df, trend)
    if not ok:
        return None, f"тренд {trend} не підтверджений: {why}", er
    return trend, source, er


def compute_volume_profile(window: pd.DataFrame, low: float, high: float):
    if high <= low:
        mid = (high + low) / 2
        return [{"lo": mid, "hi": mid, "vol": 1.0, "touches": 1, "above": 1, "below": 1}]
    zone_size = (high - low) / POC_ZONES
    touches = [0] * POC_ZONES
    vol = [0.0] * POC_ZONES
    above = [0] * POC_ZONES
    below = [0] * POC_ZONES
    has_vol = "Volume" in window.columns and window["Volume"].sum() > 0
    for _, row in window.iterrows():
        z_lo = max(0, min(POC_ZONES - 1, int((row["Low"] - low) / zone_size)))
        z_hi = max(0, min(POC_ZONES - 1, int((row["High"] - low) / zone_size)))
        span = z_hi - z_lo + 1
        v = (row["Volume"] / span) if has_vol else (1.0 / span)
        for z in range(z_lo, z_hi + 1):
            touches[z] += 1
            vol[z] += v
        above[z_lo] += 1
        below[z_hi] += 1
    return [{"lo": low + zone_size * i, "hi": low + zone_size * (i + 1),
             "vol": vol[i], "touches": touches[i], "above": above[i], "below": below[i]}
            for i in range(POC_ZONES)]


def split_wide_segment(idx, vols, cells, cap_width):
    lo_i, hi_i = idx[0], idx[-1]
    width = cells[hi_i]["hi"] - cells[lo_i]["lo"]
    if width <= cap_width:
        return [idx]
    if len(idx) <= 2:
        mid = len(idx) // 2
        return [idx[:mid], idx[mid:]]
    interior = idx[1:-1]
    m = min(interior, key=lambda k: vols[k])
    left = [k for k in idx if k <= m]
    right = [k for k in idx if k > m]
    return (split_wide_segment(left, vols, cells, cap_width) +
            split_wide_segment(right, vols, cells, cap_width))


def build_volume_zones(cells, max_width):
    raw = [c["vol"] for c in cells]
    total = sum(raw)
    if total <= 0:
        return []
    n = len(cells)
    vols = [sum(raw[max(0, i-1):min(n, i+2)]) / len(raw[max(0, i-1):min(n, i+2)]) for i in range(n)]
    max_vol = max(vols)
    if max_vol <= 0:
        return []
    is_valley = [vols[i] < VALLEY_FRACTION * max_vol for i in range(n)]
    zones = []
    i = 0
    while i < n:
        if is_valley[i] or raw[i] <= 0:
            i += 1
            continue
        j = i
        while j + 1 < n and raw[j + 1] > 0 and not is_valley[j + 1]:
            j += 1
        seg = list(range(i, j + 1))
        width = cells[j]["hi"] - cells[i]["lo"]
        pieces = split_wide_segment(seg, vols, cells, max_width) if width > max_width else [seg]
        for piece in pieces:
            lo_i, hi_i = piece[0], piece[-1]
            zone_vol = sum(raw[k] for k in piece)
            zones.append({
                "lo": cells[lo_i]["lo"], "hi": cells[hi_i]["hi"],
                "center": (cells[lo_i]["lo"] + cells[hi_i]["hi"]) / 2,
                "touches": sum(cells[k]["touches"] for k in piece),
                "above": sum(cells[k]["above"] for k in piece),
                "below": sum(cells[k]["below"] for k in piece),
                "share": zone_vol / total
            })
        i = j + 1
    return zones


def _mk_level(idx: int, z: dict, is_poc: bool) -> dict:
    expiry = LEVEL_EXPIRY_POC_MIN if is_poc else (LEVEL_EXPIRY_BASE_MIN if idx == 1 else LEVEL_EXPIRY_MID_MIN)
    return {"level": idx, "lo": z["lo"], "hi": z["hi"], "center": z["center"],
            "strength": z["share"], "above": z["above"], "below": z["below"],
            "is_poc": is_poc, "expiry_min": expiry}


def get_daily_profile_window(df5: pd.DataFrame) -> pd.DataFrame:
    if df5.empty:
        return df5
    today_start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    window = df5[df5.index >= today_start]
    if len(window) < MIN_DAILY_CANDLES:
        window = df5.tail(MIN_DAILY_CANDLES)
    return window


def is_zone_valid(zone: dict, df5: pd.DataFrame, pair: str, atr: float) -> bool:
    pips = 100 if "JPY" in pair else 10000
    if (zone["hi"] - zone["lo"]) * pips < atr * pips * MIN_ZONE_WIDTH_ATR:
        return False
    candles_in_zone = df5[(df5["Low"] <= zone["hi"]) & (df5["High"] >= zone["lo"])]
    return len(candles_in_zone) >= MIN_CANDLES_IN_ZONE


def is_ladder_balanced(l1: dict, l2: dict, l3: dict, pair: str) -> bool:
    l1_c, l2_c, l3_c = l1["center"], l2["center"], l3["center"]
    total = abs(l3_c - l1_c)
    if total == 0:
        return False
    if not (L2_POSITION_MIN <= abs(l2_c - l1_c) / total <= L2_POSITION_MAX):
        return False
    pips = 100 if "JPY" in pair else 10000
    if abs(l2_c - l1_c) * pips < MIN_LEVEL_DISTANCE_PIPS or abs(l3_c - l2_c) * pips < MIN_LEVEL_DISTANCE_PIPS:
        return False
    if l2.get("above", 0) < MIN_TWO_SIDED_TOUCHES or l2.get("below", 0) < MIN_TWO_SIDED_TOUCHES:
        return False
    return True


def build_entry_ladder(window_profile: pd.DataFrame, trend: str, pair: str):
    profile_low = window_profile["Low"].min()
    profile_high = window_profile["High"].max()
    atr = compute_atr(window_profile, 14)
    if atr <= 0:
        return []
    cells = compute_volume_profile(window_profile, profile_low, profile_high)
    zones = [z for z in build_volume_zones(cells, MAX_ZONE_WIDTH_ATR * atr)
             if z["touches"] >= MIN_ZONE_TOUCHES and is_zone_valid(z, window_profile, pair, atr)]
    if not zones:
        return []
    poc = max(zones, key=lambda z: z["share"])
    others = [z for z in zones if z is not poc]
    current_price = float(window_profile["Close"].iloc[-1])
    if trend == "BUY":
        if poc["center"] >= current_price:
            return []
        path = [z for z in others if poc["center"] <= z["center"] <= current_price]
        path.sort(key=lambda z: -z["center"])
    else:
        if poc["center"] <= current_price:
            return []
        path = [z for z in others if current_price <= z["center"] <= poc["center"]]
        path.sort(key=lambda z: z["center"])
    if not path:
        return []
    l1 = path[0]
    if trend == "BUY":
        l2_candidates = [z for z in path[1:] if l1["center"] > z["center"] > poc["center"]]
    else:
        l2_candidates = [z for z in path[1:] if l1["center"] < z["center"] < poc["center"]]
    if not l2_candidates:
        return []
    l2 = max(l2_candidates, key=lambda z: z["share"])
    if poc["share"] < MIN_POC_STRENGTH:
        return []
    ladder = [_mk_level(1, l1, False), _mk_level(2, l2, False), _mk_level(3, poc, True)]
    if not is_ladder_balanced(ladder[0], ladder[1], ladder[2], pair):
        return []
    return ladder


def find_last_impulse(df: pd.DataFrame):
    window = df.tail(IMPULSE_LOOKBACK_5M)
    return window["Low"].min(), window["High"].max(), window


def in_zone(price: float, zone: dict, trend: str) -> bool:
    if trend == "BUY":
        return zone["lo"] * (1 - TOLERANCE_PCT) <= price <= zone["hi"]
    return zone["lo"] <= price <= zone["hi"] * (1 + TOLERANCE_PCT)


def approach_ok(df5: pd.DataFrame, zone: dict, trend: str) -> bool:
    if len(df5) < 4:
        return False
    recent = df5.iloc[-4:-1]
    return recent["High"].max() >= zone["hi"] if trend == "BUY" else recent["Low"].min() <= zone["lo"]


def zone_is_dwelling(df5: pd.DataFrame, zone: dict) -> bool:
    if len(df5) < DWELL_LOOKBACK + 1:
        return False
    closes = df5["Close"].iloc[-(DWELL_LOOKBACK + 1):-1]
    return ((closes >= zone["lo"]) & (closes <= zone["hi"])).sum() >= DWELL_MAX_CLOSES


def zone_broken(zone: dict, df5: pd.DataFrame, trend: str) -> bool:
    if len(df5) < 2:
        return False
    c = df5.iloc[-2]
    return c["Close"] < zone["lo"] * (1 - TOLERANCE_PCT) if trend == "BUY" \
        else c["Close"] > zone["hi"] * (1 + TOLERANCE_PCT)


def is_impulsive_breakout(df5: pd.DataFrame, trend: str) -> bool:
    if len(df5) < BREAKOUT_LOOKBACK + 2:
        return False
    recent = df5.iloc[-(BREAKOUT_LOOKBACK + 1):-1]
    last = df5.iloc[-2]
    avg_range = (recent["High"] - recent["Low"]).mean()
    last_range = last["High"] - last["Low"]
    if avg_range <= 0 or last_range < avg_range * BREAKOUT_RANGE_MULT:
        return False
    body = abs(last["Close"] - last["Open"])
    if last_range <= 0 or body / last_range < 0.6:
        return False
    candle_up = last["Close"] > last["Open"]
    if trend == "BUY" and not candle_up:
        return False
    if trend == "SELL" and candle_up:
        return False
    return True


def cooldown_active(state: dict, pair: str) -> bool:
    last = state.get(f"{pair}_last_signal_epoch", 0)
    return (time.time() - last) < SIGNAL_COOLDOWN_MIN * 60 if last else False


def l1_recent_count(state: dict) -> int:
    now = time.time()
    return sum(1 for k, v in state.items()
               if k.endswith("_l1_sent_epoch") and isinstance(v, (int, float))
               and now - v < 3600)


# ============================================================
# FIX 76/80/82: метрики імпульсу підходу (ІНФО, не фільтр)
# ============================================================
def compute_rsi(closes: pd.Series, period: int = 14) -> float:
    """FIX 82: Wilder RSI (як у TradingView), не SMA."""
    if len(closes) < period + 1:
        return 50.0
    delta = closes.diff().dropna()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - 100 / (1 + rs))


def candle_pattern(df5: pd.DataFrame, trend: str) -> str:
    if len(df5) < 3:
        return ""
    c = df5.iloc[-2]
    p = df5.iloc[-3]
    rng = c["High"] - c["Low"]
    if rng <= 0:
        return ""
    body = abs(c["Close"] - c["Open"])
    upper = c["High"] - max(c["Open"], c["Close"])
    lower = min(c["Open"], c["Close"]) - c["Low"]
    if trend == "BUY" and lower >= 2 * body and lower >= 0.6 * rng:
        return "pin bar (відбій знизу)"
    if trend == "SELL" and upper >= 2 * body and upper >= 0.6 * rng:
        return "pin bar (відбій зверху)"
    p_hi, p_lo = max(p["Open"], p["Close"]), min(p["Open"], p["Close"])
    c_hi, c_lo = max(c["Open"], c["Close"]), min(c["Open"], c["Close"])
    if trend == "BUY" and c["Close"] > c["Open"] and p["Close"] < p["Open"] \
       and c_hi >= p_hi and c_lo <= p_lo and body > 0:
        return "bullish engulfing"
    if trend == "SELL" and c["Close"] < c["Open"] and p["Close"] > p["Open"] \
       and c_hi >= p_hi and c_lo <= p_lo and body > 0:
        return "bearish engulfing"
    return ""


def analyze_approach_strength(df5: pd.DataFrame, zone: dict, trend: str, atr: float) -> dict:
    out = {"speed": 0.0, "speed_word": "немає даних", "vol_ratio": None,
           "vol_word": "н/д (Yahoo FX)", "rsi": 50.0, "rsi_word": "нейтральний",
           "pattern": "", "verdict": ""}
    if len(df5) < 21 or atr <= 0:
        return out
    closes = df5["Close"]
    speed = (float(closes.iloc[-1]) - float(closes.iloc[-6])) / (5 * atr)
    if trend == "BUY":
        speed = -speed
    out["speed"] = round(speed, 2)
    out["speed_word"] = ("сильний підхід (ризик пробою)" if speed >= 0.5 else
                         "помірний підхід" if speed >= 0.2 else
                         "повільний підхід (відкат вигасає)")
    has_vol = "Volume" in df5.columns and float(df5["Volume"].tail(20).sum()) > 0
    if has_vol:
        vr = float(df5["Volume"].tail(3).mean() / df5["Volume"].tail(20).mean())
        out["vol_ratio"] = round(vr, 2)
        out["vol_word"] = ("підвищений (ризик пробою)" if vr >= 1.5 else
                           "норма" if vr >= 0.8 else "знижений (інтерес гасне)")
    rsi = compute_rsi(closes, 14)
    out["rsi"] = round(rsi, 1)
    if trend == "BUY":
        out["rsi_word"] = ("перепроданість (плюс для відскоку)" if rsi <= 30 else
                           "низький (ближче до відскоку)" if rsi <= 45 else
                           "високий (пробиття зони можливе)" if rsi >= 60 else "нейтральний")
    else:
        out["rsi_word"] = ("перекупленість (плюс для відскоку)" if rsi >= 70 else
                           "високий (ближче до відскоку)" if rsi >= 55 else
                           "низький (пробиття зони можливе)" if rsi <= 40 else "нейтральний")
    out["pattern"] = candle_pattern(df5, trend)
    plus = 0
    if (trend == "BUY" and rsi <= 40) or (trend == "SELL" and rsi >= 60):
        plus += 1
    if speed < 0.3:
        plus += 1
    if has_vol and out["vol_ratio"] < 1.2:
        plus += 1
    if out["pattern"]:
        plus += 1
    out["verdict"] = "умови відскоку: " + {0: "слабкі", 1: "слабкі", 2: "помірні",
                                           3: "хороші", 4: "дуже хороші"}[plus]
    return out


# ============================================================
# Telegram + outbox (FIX 77: force)
# ============================================================
def send_telegram_message(html_text: str, force: bool = False):
    if not force and not in_trading_window():
        print("[Telegram] пропущено — поза торговим вікном")
        return False, {}
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": html_text,
                                        "parse_mode": "HTML"}, timeout=15)
    except Exception as e:
        print(f"[Telegram error] {e}")
        return False, {"error": str(e)}
    if resp.status_code != 200:
        print(f"[Telegram error] {resp.status_code}: {resp.text}")
        return False, {"error": resp.text}
    try:
        res = resp.json().get("result", {})
        return True, {"message_id": res.get("message_id"), "date": res.get("date")}
    except Exception:
        return True, {}


def send_telegram_photo(image_bytes: bytes, caption: str = "") -> bool:
    if not PIL_OK or not image_bytes:
        return False
    if not in_trading_window():
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    try:
        resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption},
                             files={"photo": ("signal.png", image_bytes, "image/png")},
                             timeout=20)
        if resp.status_code != 200:
            print(f"[Telegram photo error] {resp.status_code}")
            return False
        return True
    except Exception as e:
        print(f"[Telegram photo error] {e}")
        return False


def outbox_add(state: dict, signal_id: str, payload: dict) -> None:
    state.setdefault("outbox", []).append(
        {"id": signal_id, "status": "SENDING", "ts": time.time(), "payload": payload})
    save_state(state)


def outbox_set(state: dict, signal_id: str, status: str, meta: dict = None) -> None:
    for ob in state.get("outbox", []):
        if ob["id"] == signal_id:
            ob["status"] = status
            if meta:
                ob["meta"] = meta
    save_state(state)


def startup_recovery(state: dict) -> None:
    cleanup_state(state)
    for ob in state.get("outbox", []):
        if ob["status"] == "SENDING":
            ob["status"] = "SEND_UNKNOWN"
        elif ob["status"] == "SENT" and not journal_has_id(ob["id"]):
            row = dict(ob.get("payload", {}))
            row["sent"] = True
            row["reason"] = "recovered"
            journal_write(row)
    state["outbox"] = state.get("outbox", [])[-50:]
    save_state(state)


# ============================================================
# Журнали (ідемпотентні)
# ============================================================
def _tail_ids(path: str, id_field: str, n: int = 400) -> set:
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        return {r.get(id_field) for r in rows[-n:] if r.get(id_field)}
    except Exception:
        return set()


def journal_has_id(signal_id: str) -> bool:
    return signal_id in _tail_ids(JOURNAL_FILE, "signal_id")


def journal_write(row: dict) -> None:
    sid = row.get("signal_id")
    if sid and sid in _tail_ids(JOURNAL_FILE, "signal_id"):
        return
    new_file = not os.path.exists(JOURNAL_FILE)
    with open(JOURNAL_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=JOURNAL_FIELDS, restval="")
        if new_file:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in JOURNAL_FIELDS})
        f.flush()
        os.fsync(f.fileno())


def outcome_write(row: dict) -> None:
    oid = row.get("outcome_id")
    if oid and oid in _tail_ids(OUTCOMES_FILE, "outcome_id"):
        return
    new_file = not os.path.exists(OUTCOMES_FILE)
    with open(OUTCOMES_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=OUTCOME_FIELDS, restval="")
        if new_file:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in OUTCOME_FIELDS})
        f.flush()
        os.fsync(f.fileno())


# ============================================================
# НОВИНИ (FIX 79: старий кеш + backoff + escape)
# ============================================================
def _news_event_ok(e: dict) -> bool:
    imp = e.get("impact")
    if imp == "High":
        return True
    if imp == "Medium":
        title = e.get("title", "").lower()
        return any(k in title for k in MEDIUM_BLOCK_KEYWORDS)
    return False


def _load_news_cache():
    if not os.path.exists(NEWS_CACHE_FILE):
        return None
    try:
        with open(NEWS_CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _parse_events(raw: list) -> list:
    out = []
    for e in raw:
        if not _news_event_ok(e) or e.get("country") not in WATCHED_CURRENCIES:
            continue
        try:
            t = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(TZ)
        except Exception:
            continue
        out.append({"title": e["title"], "currency": e["country"], "time": t})
    return out


def fetch_high_impact_events():
    global _NEWS_NEXT_RETRY_TS
    now = datetime.now(TZ)
    cache = _load_news_cache()
    if cache and cache.get("fetched_at"):
        try:
            age = (now - datetime.fromisoformat(cache["fetched_at"])).total_seconds() / 3600
            if age < NEWS_CACHE_TTL_HOURS:
                return _parse_events(cache["data"])
        except Exception:
            pass
    if time.time() < _NEWS_NEXT_RETRY_TS:
        return _parse_events(cache["data"]) if cache else []
    try:
        resp = requests.get(NEWS_CALENDAR_URL, timeout=15)
        if resp.status_code == 200:
            raw = resp.json()
            with open(NEWS_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": now.isoformat(), "data": raw}, f)
            _NEWS_NEXT_RETRY_TS = 0.0
            return _parse_events(raw)
        _NEWS_NEXT_RETRY_TS = time.time() + NEWS_RETRY_BACKOFF_SEC
        print(f"[новини] HTTP {resp.status_code} — старий кеш + backoff 15 хв")
    except Exception as e:
        _NEWS_NEXT_RETRY_TS = time.time() + NEWS_RETRY_BACKOFF_SEC
        print(f"[новини] збій ({e}) — старий кеш + backoff 15 хв")
    if cache:
        return _parse_events(cache["data"])
    return []


def news_health_alert(state: dict) -> None:
    if not in_trading_window():
        return
    age_h = 999.0
    cache = _load_news_cache()
    if cache and cache.get("fetched_at"):
        try:
            age_h = (datetime.now(TZ) - datetime.fromisoformat(cache["fetched_at"])).total_seconds() / 3600
        except Exception:
            age_h = 999.0
    if age_h > NEWS_MAX_AGE_HOURS and (time.time() - state.get("last_news_alert", 0)) > 86400:
        if send_telegram_message(
            f"⚠️ <b>Календар новин недоступний</b> (останнє оновлення: {age_h:.0f} год тому).\n"
            f"Фільтр працює на СТАРОМУ кеші — перед входом перевіряй календар брокера вручну!"
        )[0]:
            state["last_news_alert"] = time.time()


def send_daily_news_calendar(state: dict) -> None:
    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    if state.get("last_news_calendar") == today:
        return
    events = fetch_high_impact_events()
    todays = sorted([e for e in events
                     if e["time"].strftime("%Y-%m-%d") == today
                     and e["time"] >= now - timedelta(minutes=NEWS_AFTER_MIN)],
                    key=lambda e: e["time"])
    lines = [f"📅 <b>Календар новин на {today} (дані бота)</b>"]
    if todays:
        for e in todays[:14]:
            lines.append(f"• {e['time'].strftime('%H:%M')} {e['currency']} — {html.escape(e['title'])}")
        if len(todays) > 14:
            lines.append(f"• …і ще {len(todays) - 14}")
    else:
        lines.append("• важливих новин у списку немає (High + білий список Medium)")
    lines.append(f"<i>Бот блокує відповідні пари за {NEWS_BEFORE_MIN} хв до і {NEWS_AFTER_MIN} хв після кожної події.</i>")
    if send_telegram_message("\n".join(lines))[0]:
        state["last_news_calendar"] = today


def maybe_send_news_warning(pair: str, event: dict, state: dict) -> None:
    key = f"news_{event['title']}_{event['time'].strftime('%Y%m%d%H%M')}"
    if state.get(key):
        return
    delta = (event["time"] - datetime.now(TZ)).total_seconds() / 60
    when = (f"Скоро вихід: {event['time'].strftime('%H:%M')} (Kyiv)" if delta >= 0 else
            f"Новина ВИЙШЛА о {event['time'].strftime('%H:%M')} (Kyiv), вікно блокування ще діє")
    msg = (f"⚠️ <b>Важлива новина: {html.escape(event['title'])} ({event['currency']})</b>\n{when}\n"
           f"Бот блокує всі пари з {event['currency']} за {NEWS_BEFORE_MIN} хв до "
           f"і {NEWS_AFTER_MIN} хв після.\nРекомендація: не торгуй ці валюти вручну у цьому вікні.")
    if send_telegram_message(msg)[0]:
        state[key] = time.time()


def feed_frozen_alert(state: dict) -> None:
    if not in_trading_window() or len(SCAN_STALE) < len(PAIRS):
        return
    if (time.time() - state.get("last_feed_alert", 0)) > 86400:
        if send_telegram_message(
            "⚠️ <b>Фід замер</b>: усі 21 пари повертають застарілі свічки. "
            "Сигнали призупинено, поки дані не оновляться."
        )[0]:
            state["last_feed_alert"] = time.time()


# ============================================================
# Облік результатів
# ============================================================
def close_for_expiry(pair: str, expiry_ts: float):
    df = fetch_candles(pair, "5m", "1d")
    err = validate_frame(df)
    if err:
        return None, err
    for ts, row in df.iterrows():
        bo = ts.timestamp()
        if bo <= expiry_ts < bo + 300:
            return (float(row["Close"]), bo, bo + 300), ""
    return None, "bar not found"


def finalize_outcome(state: dict, o: dict, result: str, exit_price, bar_open, bar_close,
                     reason: str, now: float, lag: float = 0.0) -> None:
    pair = o["pair"]
    sid_ok = o.get("series_id") == state.get(f"{pair}_series_id")
    outcome_write({
        "ts": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "pair": pair.replace("=X", ""),
        "direction": o["dir"], "entry_price": float(round(o["entry"], 5)),
        "exit_price": float(round(exit_price, 5)) if exit_price is not None else "",
        "result": result, "strength_pct": o.get("strength_pct", ""),
        "atr_ratio": o.get("atr_ratio", ""), "outcome_id": o.get("outcome_id", ""),
        "signal_id": o.get("signal_id", ""), "series_id": o.get("series_id", ""),
        "level": o.get("level", ""), "expiry_ts": int(o.get("expiry_ts", 0)),
        "expected_bar_open_ts": int(bar_open) if bar_open else "",
        "bar_close_ts": int(bar_close) if bar_close else "",
        "source": "M5_close" if bar_close else "none",
        "sample_lag_sec": int(lag), "reason": reason})
    print(f"[результат] {pair} {o['dir']} L{o.get('level')}: {result}"
          + (f" ({reason})" if reason else ""))
    if not sid_ok:
        return
    level = o.get("level", 1)
    if result == "WIN":
        state[f"{pair}_frozen_until"] = now + FREEZE_MIN * 60
        state[f"{pair}_series_state"] = "SCANNING"
        state[f"{pair}_series_id"] = None
        state[f"{pair}_done_sig"] = o.get("sig", "")
    elif result == "LOSS":
        if level == 1:
            state[f"{pair}_series_state"] = "L2_ACTIVE"
            state[f"{pair}_series_started_at"] = now
        elif level == 2:
            state[f"{pair}_series_state"] = "WAITING_L3"
            state[f"{pair}_waiting_l3_since"] = now
        else:
            state[f"{pair}_frozen_until"] = now + FREEZE_MIN * 60
            state[f"{pair}_series_state"] = "SCANNING"
            state[f"{pair}_series_id"] = None
            state[f"{pair}_done_sig"] = o.get("sig", "")
    else:
        state[f"{pair}_frozen_until"] = now + FREEZE_MIN * 60
        state[f"{pair}_series_state"] = "SCANNING"
        state[f"{pair}_series_id"] = None


def process_outcomes(state: dict) -> None:
    pending = state.get("pending_outcomes", [])
    if not pending:
        return
    now = time.time()
    still = []
    for o in pending:
        if now < o["due_ts"]:
            still.append(o)
            continue
        if o.get("next_retry_ts") and now < o["next_retry_ts"]:
            still.append(o)
            continue
        (price_info, err) = close_for_expiry(o["pair"], o["expiry_ts"])
        bad = price_info is None or not sane_price(price_info[0], o["entry"])
        if bad:
            o["retries"] = o.get("retries", 0) + 1
            o["last_reason"] = err or "insane price"
            if o["retries"] > 5:
                finalize_outcome(state, o, "UNKNOWN", None, None, None,
                                 f"retries: {o['last_reason']}", now)
                continue
            o["next_retry_ts"] = now + OUTCOME_BACKOFF[min(o["retries"] - 1, 4)]
            still.append(o)
            continue
        close, bar_open, bar_close = price_info
        if close == o["entry"]:
            finalize_outcome(state, o, "UNKNOWN", close, bar_open, bar_close,
                             "tie", now, lag=now - bar_close)
        else:
            win = (close > o["entry"]) if o["dir"] == "BUY" else (close < o["entry"])
            finalize_outcome(state, o, "WIN" if win else "LOSS", close, bar_open,
                             bar_close, "", now, lag=now - bar_close)
    state["pending_outcomes"] = still


# ============================================================
# Траєкторія
# ============================================================
def start_trajectory(state: dict, cand: dict, signal_id: str) -> None:
    now_ts = time.time()
    state.setdefault("pending_trajectory", []).append({
        "pair": cand["pair"], "direction": cand["trend"], "entry": cand["entry"],
        "signal_ts": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "signal_id": signal_id,
        "strength_pct": cand["strength_pct"], "atr_ratio": cand.get("atr_ratio", 1.0),
        "strength_bucket": classify_strength(cand["strength_pct"] / 100.0),
        "hour_utc": cand.get("hour_utc", 0), "day_of_week": cand.get("day_of_week", 0),
        "is_cpi_day": cand.get("is_cpi_day", False),
        "checks": [{"min": m, "due_ts": now_ts + m * 60, "price": None,
                    "status": "", "lag": None, "attempts": 0} for m in TRAJECTORY_POINTS]})


def process_trajectory(state: dict) -> None:
    pending = state.get("pending_trajectory", [])
    if not pending:
        return
    now = time.time()
    still = []
    for t in pending:
        all_done = True
        for ch in t["checks"]:
            if ch["status"]:
                continue
            if now < ch["due_ts"] - TRAJ_EARLY_SEC:
                all_done = False
                continue
            if now <= ch["due_ts"] + TRAJ_LATE_SEC:
                p = fetch_fast_price(t["pair"])
                if p is not None and sane_price(p, t["entry"]):
                    ch["price"] = round(p, 5)
                    ch["status"] = "OK"
                    ch["lag"] = int(now - ch["due_ts"])
                else:
                    ch["attempts"] += 1
                    if ch["attempts"] >= TRAJ_MAX_ATTEMPTS:
                        ch["status"] = "UNKNOWN"
                    else:
                        all_done = False
                        continue
            else:
                ch["status"] = "UNKNOWN"
        if all_done:
            _write_trajectory(t)
        else:
            still.append(t)
    state["pending_trajectory"] = still


def _write_trajectory(t: dict) -> None:
    row = {"signal_ts": t["signal_ts"], "pair": t["pair"].replace("=X", ""),
           "direction": t["direction"], "entry_price": t["entry"],
           "strength_pct": t["strength_pct"], "atr_ratio": t["atr_ratio"],
           "strength_bucket": t["strength_bucket"], "hour_utc": t["hour_utc"],
           "day_of_week": t["day_of_week"], "is_cpi_day": t["is_cpi_day"],
           "signal_id": t.get("signal_id", ""),
           "lag_max_sec": max([ch.get("lag") or 0 for ch in t["checks"]])}
    for ch in t["checks"]:
        m = ch["min"]
        row[f"p{m}m"] = ch["price"] if ch["price"] is not None else ""
        if ch["price"] is None:
            row[f"res{m}m"] = "UNKNOWN"
        elif ch["price"] == t["entry"]:
            row[f"res{m}m"] = "UNKNOWN"
        elif t["direction"] == "BUY":
            row[f"res{m}m"] = "WIN" if ch["price"] > t["entry"] else "LOSS"
        else:
            row[f"res{m}m"] = "WIN" if ch["price"] < t["entry"] else "LOSS"
    new_file = not os.path.exists(TRAJECTORY_FILE)
    with open(TRAJECTORY_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRAJECTORY_FIELDS, restval="")
        if new_file:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in TRAJECTORY_FIELDS})
        f.flush()
        os.fsync(f.fileno())


# ============================================================
# ЗВІТИ (FIX 77)
# ============================================================
def send_daily_report(state: dict) -> None:
    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    if state.get("last_daily_report") == today:
        return
    if now.weekday() >= 5:
        return
    cutoff = now.replace(hour=DAILY_REPORT_HOUR, minute=DAILY_REPORT_MINUTE,
                         second=0, microsecond=0)
    if now < cutoff:
        return
    signals = []
    if os.path.exists(JOURNAL_FILE):
        with open(JOURNAL_FILE, "r", encoding="utf-8") as f:
            signals = [r for r in csv.DictReader(f)
                       if r.get("ts", "").startswith(today) and r.get("sent") == "True"]
    outcomes = []
    if os.path.exists(OUTCOMES_FILE):
        with open(OUTCOMES_FILE, "r", encoding="utf-8") as f:
            outcomes = [r for r in csv.DictReader(f) if r.get("ts", "").startswith(today)]
    wins = sum(1 for o in outcomes if o.get("result") == "WIN")
    losses = sum(1 for o in outcomes if o.get("result") == "LOSS")
    unknown = sum(1 for o in outcomes if o.get("result") == "UNKNOWN")
    msg = (f"📊 <b>Підсумок дня: {today}</b>\n📍 Сигналів відправлено: {len(signals)}\n"
           f"✅ WIN: {wins} | ❌ LOSS: {losses} | ❓ UNKNOWN: {unknown}\n")
    if wins + losses > 0:
        msg += f"📈 Winrate (без UNKNOWN): <b>{wins / (wins + losses) * 100:.1f}%</b>\n"
    if send_telegram_message(msg, force=True)[0]:
        state["last_daily_report"] = today


def send_weekly_tech_report(state: dict) -> None:
    now = datetime.now(TZ)
    if now.weekday() != WEEKLY_REPORT_DAY or now.hour < WEEKLY_REPORT_HOUR:
        return
    week_key = now.strftime("%Y-%W")
    if state.get("last_weekly_report") == week_key:
        return
    if send_telegram_message(
            f"📊 <b>Тижневий технічний звіт</b>\n⏰ {now.strftime('%Y-%m-%d %H:%M')} (Kyiv)",
            force=True)[0]:
        state["last_weekly_report"] = week_key


# ============================================================
# PNG-карта M5 (FIX 78)
# ============================================================
def _load_font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _hex_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def blend(bg_hex: str, fg_hex: str, alpha: float) -> str:
    b = _hex_rgb(bg_hex)
    f = _hex_rgb(fg_hex)
    return "#%02X%02X%02X" % tuple(round(b[i] + (f[i] - b[i]) * alpha) for i in range(3))


def volatility_label(atr_ratio: float) -> tuple:
    if atr_ratio < 0.75:
        return "слабка", "#9E9E9E"
    elif atr_ratio < 1.10:
        return "помірна", "#66BB6A"
    elif atr_ratio < 1.40:
        return "висока", "#FFA726"
    return "дуже висока", "#EF5350"


def render_signal_card(df5: pd.DataFrame, ladder: list, entry_price: float,
                      trend: str, level_idx: int, pair: str, approach: dict = None) -> bytes:
    if not PIL_OK or df5.empty or not ladder:
        return b""
    try:
        width, height = 1400, 960
        bg = "#1E1E1E"
        img = Image.new("RGB", (width, height), bg)
        draw = ImageDraw.Draw(img)

        font_big = _load_font(22)
        font_mid = _load_font(18)
        font_sm = _load_font(14)
        font_label = _load_font(16)

        chart_left, chart_right = 40, 1080
        chart_top, chart_bottom = 90, 700
        n_candles = min(len(df5), 120)
        candles = df5.tail(n_candles)
        price_min = float(candles["Low"].min())
        price_max = float(candles["High"].max())
        price_pad = (price_max - price_min) * 0.08
        price_min -= price_pad
        price_max += price_pad
        candle_w = (chart_right - chart_left) / n_candles

        def y_for(p):
            return chart_top + (chart_bottom - chart_top) * (1 - (p - price_min) / (price_max - price_min))

        def clamp_y(y):
            return max(chart_top, min(chart_bottom, y))

        zone_colors = {1: ("#2196F3", "L1"), 2: ("#FF9800", "L2"), 3: ("#4CAF50", "POC")}
        for lvl in ladder:
            col, lbl = zone_colors[lvl["level"]]
            y1 = clamp_y(y_for(lvl["hi"]))
            y2 = clamp_y(y_for(lvl["lo"]))
            if y2 <= y1:
                continue
            draw.rectangle([(chart_left, y1), (chart_right, y2)],
                           fill=blend(bg, col, 0.30), outline=col)
            yc = (y1 + y2) / 2
            draw.text((1310, yc - 26), lbl, fill=col, font=font_label)
            draw.text((1310, yc - 6), f"{lvl['lo']:.5f}", fill=col, font=font_sm)
            draw.text((1310, yc + 12), f"{lvl['hi']:.5f}", fill=col, font=font_sm)

        for i, (_, c) in enumerate(candles.iterrows()):
            x = chart_left + i * candle_w + candle_w / 2
            color = "#26A69A" if c["Close"] >= c["Open"] else "#EF5350"
            body_top = y_for(max(c["Open"], c["Close"]))
            body_bot = y_for(min(c["Open"], c["Close"]))
            body_h = max(1, body_bot - body_top)
            draw.line([(x, y_for(c["High"])), (x, y_for(c["Low"]))], fill=color, width=1)
            draw.rectangle([(x - candle_w * 0.35, body_top),
                            (x + candle_w * 0.35, body_top + body_h)], fill=color)

        y_entry = clamp_y(y_for(entry_price))
        draw.line([(chart_left, y_entry), (chart_right, y_entry)], fill="white", width=2)
        draw.rectangle([(chart_right - 215, y_entry - 14), (chart_right - 4, y_entry + 14)],
                       fill=blend(bg, "#FFFFFF", 0.15))
        draw.text((chart_right - 208, y_entry - 9), f"ВХІД {entry_price:.5f}",
                  fill="white", font=font_label)

        cur = float(candles["Close"].iloc[-1])
        y_cur = clamp_y(y_for(cur))
        draw.ellipse([(chart_right - 10, y_cur - 6), (chart_right + 2, y_cur + 6)],
                     fill="yellow", outline="white")
        draw.text((chart_left + 8, max(chart_top, y_cur - 24)), f"Зараз: {cur:.5f}",
                  fill="yellow", font=font_label)

        vp_left, vp_right = 1090, 1300
        cells = compute_volume_profile(candles, price_min + price_pad, price_max - price_pad)
        vols = [c["vol"] for c in cells]
        max_vol = max(vols) if vols and max(vols) > 0 else 1.0
        for i, cell in enumerate(cells):
            y1 = clamp_y(y_for(cell["hi"]))
            y2 = clamp_y(y_for(cell["lo"]))
            if y2 <= y1:
                continue
            w = vols[i] / max_vol * (vp_right - vp_left - 10)
            color = "#FF9800" if vols[i] > max_vol * 0.7 else "#2196F3"
            draw.rectangle([(vp_right - w, y1), (vp_right, y2)], fill=blend(bg, color, 0.7))
        draw.text((vp_left + 60, chart_top - 26), "Об'єм", fill="white", font=font_label)

        clean_pair = pair.replace("=X", "")
        direction_txt = "BUY (CALL)" if trend == "BUY" else "SELL (PUT)"
        time_str = datetime.now(TZ).strftime("%H:%M")
        level = next((l for l in ladder if l["level"] == level_idx), ladder[0])
        expiry = level["expiry_min"]
        header = f"{clean_pair} · {direction_txt} · Рівень L{level_idx} · {expiry} хв · {time_str} Kyiv"
        draw.text((40, 15), header, fill="white", font=font_big)
        zone_strength = float(level["strength"]) * 100
        draw.text((40, 45), f"Сила зони: {zone_strength:.1f}%", fill="#AAAAAA", font=font_mid)

        atr_ratio = compute_atr_ratio(candles, 14, 20)
        vol_label, vol_color = volatility_label(atr_ratio)
        y_txt = 730
        if approach:
            vol_txt = "н/д" if approach["vol_ratio"] is None else f"{approach['vol_ratio']:.2f}x"
            line = (f"Підхід: шв. {approach['speed']:.2f} ({approach['speed_word']}) · "
                    f"об'єм {vol_txt} ({approach['vol_word']})")
            if approach["pattern"]:
                line += f" · {approach['pattern']}"
            draw.text((40, y_txt), line, fill="#AAAAAA", font=font_sm)
            draw.text((40, y_txt + 22),
                      f"RSI M5: {approach['rsi']:.1f} ({approach['rsi_word']}) · {approach['verdict']}",
                      fill="#AAAAAA", font=font_sm)
            y_txt += 52
        draw.text((40, y_txt),
                  f"Волатильність: {vol_label} (ATR ratio {atr_ratio:.2f})",
                  fill=vol_color, font=font_mid)
        draw.text((40, y_txt + 30),
                  f"Драбина: L1 ({ladder[0]['lo']:.5f}-{ladder[0]['hi']:.5f})  "
                  f"L2 ({ladder[1]['lo']:.5f}-{ladder[1]['hi']:.5f})  "
                  f"POC ({ladder[2]['lo']:.5f}-{ladder[2]['hi']:.5f})",
                  fill="#AAAAAA", font=font_sm)

        buf = BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception as e:
        print(f"[карта] помилка рендеру: {e}")
        return b""


# ============================================================
# GitHub sync (FIX 85)
# ============================================================
def push_journal_to_github(filename: str, state: dict) -> None:
    if not GITHUB_TOKEN:
        return
    path = os.path.join(BASE_DIR, filename)
    if not os.path.exists(path):
        return
    try:
        with open(path, "rb") as f:
            local_bytes = f.read()
        if len(local_bytes) > GITHUB_MAX_BYTES:
            print(f"[github sync] {filename}: >1 МБ — пропуск (Contents API)")
            return
        local_sha1 = hashlib.sha1(f"blob {len(local_bytes)}\0".encode() + local_bytes).hexdigest()

        api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{filename}"
        headers = {"Authorization": f"Bearer {GITHUB_TOKEN}",
                   "Accept": "application/vnd.github.v3+json"}
        get_resp = requests.get(api_url, headers=headers, timeout=15)
        remote_sha = None
        if get_resp.status_code == 200:
            remote_data = get_resp.json()
            remote_sha = remote_data.get("sha")
            try:
                remote_bytes = base64.b64decode(remote_data.get("content", ""))
                remote_sha1 = hashlib.sha1(f"blob {len(remote_bytes)}\0".encode() + remote_bytes).hexdigest()
                if remote_sha1 == local_sha1:
                    return
            except Exception:
                pass
        elif get_resp.status_code != 404:
            return

        payload = {
            "message": f"auto-sync {filename} {datetime.now(TZ).strftime('%Y-%m-%d %H:%M')}",
            "content": base64.b64encode(local_bytes).decode("ascii"),
        }
        if remote_sha:
            payload["sha"] = remote_sha
        resp = requests.put(api_url, headers=headers, json=payload, timeout=20)
        if resp.status_code in (200, 201):
            state[f"gh_sync_{filename}"] = time.time()
        elif resp.status_code in (409, 429):
            pass
    except Exception as e:
        print(f"[github sync] {filename}: {e}")


def push_all_journals(state: dict) -> None:
    last_push = state.get("gh_last_push_ts", 0)
    if time.time() - last_push < GITHUB_PUSH_INTERVAL_SEC:
        return
    if not in_trading_window() and (time.time() - last_push) < 6 * 3600:
        return
    for fn in GITHUB_PUSH_FILES:
        push_journal_to_github(fn, state)
    state["gh_last_push_ts"] = time.time()


# ============================================================
# ДИЗАЙН ПОВІДОМЛЕНЬ
# ============================================================
def _vis_len(t: str) -> int:
    return sum(2 if ord(c) >= 0x2100 else 1 for c in t)


def color_frame(lines: list, sq: str) -> str:
    top = sq * ((max(_vis_len(t) for t in lines) + 5) // 2)
    return "\n".join([top, *[f"{sq} {t} {sq}" for t in lines], top])


def bar(value: float, vmax: float, size: int = 10) -> str:
    n = max(0, min(size, round(value / vmax * size)))
    return "█" * n + "░" * (size - n)


def metric(icon, value, vmax, name, val_txt, label):
    return f"<code>[{bar(value, vmax)}]</code> {icon} {name} <code>{val_txt}</code> — {label}"


def format_signal(pair: str, trend: str, price: float, level: dict, breakout: bool,
                  source: str, score: float, er: float,
                  er5: float = 0.0, loc_dir: str = "", approach: dict = None) -> str:
    clean_pair = pair.replace("=X", "")
    strength_class = "strong" if score >= 80 else "medium" if score >= 50 else "weak" if score >= 30 else "vweak"
    e, strength_label = STRENGTH[strength_class]
    c, arrow, dtx = DIRECTION[trend]
    sq = "🟩" if trend == "BUY" else "🟥"
    pct = round(score / MAX_SCORE * 100)
    zone_power = float(level["strength"]) * 100
    zone_r = "vweak" if zone_power < 5 else "weak" if zone_power < 10 else "medium" if zone_power < 15 else "strong"
    trend_r = "strong" if er >= 0.45 else "medium" if er >= 0.30 else "weak" if er >= 0.22 else "vweak"
    pullback_r = "strong" if er5 >= 0.30 else "medium" if er5 >= 0.15 else "weak" if er5 >= 0.10 else "vweak"
    side = "підтримка" if trend == "BUY" else "опір"
    level_note = {1: "перший ретест після пробою", 2: "перекриття х2 (серія після мінуса)",
                  3: "фінальне перекриття (POC)"}[level["level"]]
    if zone_power < 5:
        advice = "зона дуже слабка за об'ємом — краще пропустити або чекати наступний рівень."
    elif zone_power < 10:
        advice = "зона слабка — не перекривай ставку."
    elif er < 0.20:
        advice = "тренд слабкий — обережно."
    elif er >= 0.30 and zone_power >= 10:
        advice = "сильний сетап — можна входити."
    else:
        advice = "нейтральний сетап — на твій розсуд."
    warning = ""
    if loc_dir:
        pullback = (loc_dir == "up" and trend == "SELL") or (loc_dir == "down" and trend == "BUY")
        with_sig = (loc_dir == "up" and trend == "BUY") or (loc_dir == "down" and trend == "SELL")
        if pullback:
            warning = ("відкат ще імпульсний — може пробити зону, чекай реакції" if er5 >= 0.30
                       else "відкат вигас біля зони — гарні умови для входу")
        elif with_sig:
            warning = "ціна вже йде за сигналом — запізнення або пробій"
    if breakout:
        warning = "імпульсна свічка зараз — входь тільки в зоні, не женись за ціною"
    time_str = datetime.now(TZ).strftime("%H:%M")
    L = [color_frame([f"{c} {arrow} {clean_pair} · {dtx}",
                      f"{e} {strength_label} · ⏱ {level['expiry_min']} хв · {time_str}"], sq),
         f"📍 <b>Рівень {level['level']}</b> — {level_note}",
         f"💰 {side.capitalize()}: <code>{level['lo']:.5f} – {level['hi']:.5f}</code>",
         f"🎯 Вхід: <code>{price:.5f}</code>", DIV,
         f"📊 <b>ДАШБОРД СИГНАЛУ</b>",
         f"<code>[{bar(score, MAX_SCORE)}]</code> <b>Сила сигналу</b> <code>{score:.0f}/{MAX_SCORE}</code> · {pct}%",
         metric(ICON[zone_r], zone_power, SCALE["zone"], "Сила зони", f"{zone_power:.1f}%",
                {"vweak": "дуже слабка", "weak": "слабка", "medium": "помірна", "strong": "сильна"}[zone_r]),
         metric(ICON[trend_r], er, SCALE["trend"], "Тренд M30", f"{er:.2f}",
                {"vweak": "слабкий", "weak": "помірний", "medium": "сильний", "strong": "дуже сильний"}[trend_r]),
         metric(ICON[pullback_r], er5, SCALE["pullback"], "Відкат M5", f"{er5:.2f}",
                {"vweak": "слабкий", "weak": "помірний", "medium": "сильний", "strong": "дуже сильний"}[pullback_r])]
    if approach:
        vol_txt = "н/д" if approach["vol_ratio"] is None else f"{approach['vol_ratio']:.2f}x"
        L += [DIV, "🔥 <b>ІМПУЛЬС ПІДХОДУ</b> <i>(інфо, не фільтр)</i>",
              f"Швидкість: <code>{approach['speed']:.2f}</code> — {approach['speed_word']} · "
              f"Об'єм: <code>{vol_txt}</code> — {approach['vol_word']}"]
        rsi_line = f"RSI M5: <code>{approach['rsi']:.1f}</code> — {approach['rsi_word']}"
        if approach["pattern"]:
            rsi_line += f" · Свічка: <b>{html.escape(approach['pattern'])}</b>"
        L.append(rsi_line)
        L.append(f"💡 {approach['verdict']}")
    if warning:
        L.append(f"⚠️ <i>{warning}</i>")
    L += [DIV, f"💡 <b>Висновок:</b> {advice}",
          f"🕐 <i>{datetime.now(TZ).strftime('%d.%m.%Y %H:%M')} · Kyiv</i>"]
    return "\n".join(L)


# ============================================================
# ОЦІНКА ПАРИ (FIX 81: заморозка драбини під час серії)
# ============================================================
def _skip(pair: str, reason: str, stale: bool = False):
    SCAN_LOG.append((pair.replace("=X", ""), reason))
    if stale:
        SCAN_STALE.append(pair)
    return None


def _pending_for(state: dict, pair: str, level: int, series_id):
    return next((o for o in state.get("pending_outcomes", [])
                 if o["pair"] == pair and o.get("level") == level
                 and o.get("series_id") == series_id), None)


def evaluate_pair(pair: str, state: dict, news_events: list):
    clean = pair.replace("=X", "")
    matched = []
    for ev in news_events:
        if ev["currency"] in (clean[:3], clean[3:6]) and \
           -NEWS_AFTER_MIN <= (ev["time"] - datetime.now(TZ)).total_seconds() / 60 <= NEWS_BEFORE_MIN:
            matched.append(ev)
    if matched:
        for ev in matched:
            maybe_send_news_warning(pair, ev, state)
        return _skip(pair, f"БЛОК НОВИНА {matched[0]['title']} ({matched[0]['time'].strftime('%H:%M')})")

    series_state = state.get(f"{pair}_series_state", "SCANNING")
    series_id = state.get(f"{pair}_series_id")
    series_active = series_state != "SCANNING"
    if time.time() < state.get(f"{pair}_frozen_until", 0):
        return _skip(pair, "заморожена після серії")

    now_ts = time.time()
    cached = _TREND_CACHE.get(pair)
    if cached and now_ts - cached[0] < TREND_CACHE_MIN * 60:
        trend, source, er, last_bar = cached[1], cached[2], cached[3], cached[4]
        if now_ts - last_bar > STALE_M30_SEC:
            _TREND_CACHE.pop(pair, None)
            return _skip(pair, "M30 stale (кеш)", stale=True)
        if trend is None:
            return _skip(pair, f"— тренд M30: {source} (кеш)")
    else:
        df30 = fetch_candles(pair, interval="30m", period="14d")
        err = validate_frame(df30)
        if err:
            return _skip(pair, f"M30 invalid: {err}")
        age = bar_age_sec(df30)
        if age > STALE_M30_SEC:
            return _skip(pair, f"M30 stale ({age:.0f} c)", stale=True)
        trend, source, er = analyze_trend_30m(df30)
        _TREND_CACHE[pair] = (now_ts, trend, source, er, df30.index[-1].timestamp())
        if trend is None:
            return _skip(pair, f"— тренд M30: {source}")

    df5 = fetch_candles(pair, interval="5m", period="3d")
    err = validate_frame(df5)
    if err:
        return _skip(pair, f"M5 invalid: {err}")
    age5 = bar_age_sec(df5)
    if age5 > STALE_M5_SEC:
        return _skip(pair, f"M5 stale ({age5:.0f} c)", stale=True)
    if len(df5) < IMPULSE_LOOKBACK_5M:
        return _skip(pair, "мало даних M5")

    low, high, window = find_last_impulse(df5)
    impulse_range = high - low
    if impulse_range <= 0:
        return _skip(pair, "немає імпульсу на M5")
    current_price = float(df5["Close"].iloc[-1])
    pullback_depth = ((high - current_price) / impulse_range if trend == "BUY"
                      else (current_price - low) / impulse_range)
    if pullback_depth < MIN_PULLBACK_FRACTION:
        return _skip(pair, f"{trend} — відкат замалий ({pullback_depth:.2f})")

    digits = 3 if "JPY" in pair else 4
    sig = f"{low:.{digits}f}|{high:.{digits}f}"
    if state.get(f"{pair}_done_sig") == sig:
        return _skip(pair, f"{trend} — імпульс уже відпрацьований")

    ladder_key, sig_key = f"{pair}_ladder_data", f"{pair}_ladder_sig"
    if state.get(sig_key) != sig and not series_active:
        profile_window = get_daily_profile_window(df5)
        if profile_window.empty:
            return _skip(pair, "порожній денний профіль")
        new_ladder = build_entry_ladder(profile_window, trend, pair)
        if not new_ladder:
            return _skip(pair, f"{trend} — драбина не будується (зони/POC<10%/немає Л2/нерівномірна)")
        state[ladder_key] = new_ladder
        state[sig_key] = sig
        opposite = "SELL" if trend == "BUY" else "BUY"
        for k in [k for k in list(state.keys()) if k.startswith(f"{pair}_{opposite}_level")]:
            state.pop(k, None)
    ladder = state.get(ladder_key) or []
    if not ladder:
        return _skip(pair, f"{trend} — немає драбини")
    if len(ladder) < MIN_LADDER_ZONES:
        return _skip(pair, f"{trend} — драбина < 3 рівнів")
    l1, l2, l3 = ladder[0], ladder[1], ladder[2]
    if l3["strength"] < MIN_POC_STRENGTH:
        return _skip(pair, f"{trend} — POC слабкий ({l3['strength']*100:.1f}%)")
    if cooldown_active(state, pair):
        return _skip(pair, f"{trend} — кулдаун 3 хв")

    breakout = is_impulsive_breakout(df5, trend)
    atr_ratio = compute_atr_ratio(df5, 14, 20)
    atr5 = compute_atr(df5, 14)
    now_dt = datetime.now(TZ)
    er5 = efficiency_ratio(df5["Close"], 24)
    if len(df5) >= 25:
        net5 = float(df5["Close"].iloc[-1] - df5["Close"].iloc[-25])
        loc_dir = "up" if net5 > 0 else ("down" if net5 < 0 else "flat")
    else:
        loc_dir = ""

    def calc_score(level):
        width = max(level["hi"] - level["lo"], 1e-12)
        depth = ((level["hi"] - current_price) / width if trend == "BUY"
                 else (current_price - level["lo"]) / width)
        raw = (300 * float(level["strength"]) + 20 * (1.0 - min(1.0, max(0.0, depth)))
               + (15 if level["is_poc"] else 0) + 25 * min(1.0, er / 0.5))
        return round(min(MAX_SCORE, raw), 1)

    def cand(level, next_state):
        SCAN_LOG.append((clean, f"{trend} — КАНДИДАТ L{level['level']}!"))
        return {"pair": pair, "trend": trend, "source": source, "er": round(er, 3),
                "level": level, "entry": current_price, "score": calc_score(level),
                "breakout": breakout, "sig": sig, "atr_ratio": round(atr_ratio, 3),
                "atr_value": round(atr5, 6),
                "strength_pct": float(round(float(level["strength"]) * 100, 2)),
                "er5": round(er5, 3), "loc_dir": loc_dir,
                "approach": analyze_approach_strength(df5, level, trend, atr5),
                "hour_utc": now_dt.astimezone(ZoneInfo("UTC")).hour,
                "day_of_week": now_dt.weekday(),
                "is_cpi_day": is_cpi_day_at(news_events, now_dt),
                "next_state": next_state,
                "ladder": ladder, "df5": df5}

    if series_state == "SCANNING":
        if not in_zone(current_price, l1, trend):
            return _skip(pair, f"{trend} [SCANNING] — ціна {current_price:.5f} поза зоною L1 ({l1['lo']:.5f}–{l1['hi']:.5f})")
        if not approach_ok(df5, l1, trend):
            return _skip(pair, f"{trend} [SCANNING] — у зоні L1, але немає підходу")
        if zone_is_dwelling(df5, l1):
            return _skip(pair, f"{trend} [SCANNING] — ціна «сидить» у зоні L1")
        return cand(l1, "L1_ACTIVE")

    if series_state == "L1_ACTIVE":
        if not _pending_for(state, pair, 1, series_id):
            state[f"{pair}_series_state"] = "SCANNING"
            return _skip(pair, f"{trend} [L1_ACTIVE] — немає угоди L1, стан скинуто")
        if in_zone(current_price, l2, trend):
            return cand(l2, "L2_ACTIVE")
        return _skip(pair, f"{trend} [L1_ACTIVE] — ціна поза зоною L2 ({l2['lo']:.5f}–{l2['hi']:.5f})")

    if series_state == "L2_ACTIVE":
        if time.time() - state.get(f"{pair}_series_started_at", 0) > L2_TIMEOUT_MIN * 60:
            state[f"{pair}_frozen_until"] = time.time() + FREEZE_MIN * 60
            state[f"{pair}_series_state"] = "SCANNING"
            state[f"{pair}_series_id"] = None
            return _skip(pair, f"{trend} — таймер Л2 вийшов, серія закрита")
        if zone_broken(l2, df5, trend):
            state[f"{pair}_frozen_until"] = time.time() + FREEZE_MIN * 60
            state[f"{pair}_series_state"] = "SCANNING"
            state[f"{pair}_series_id"] = None
            return _skip(pair, f"{trend} — Л2 пробито, серія закрита")
        pending2 = _pending_for(state, pair, 2, series_id)
        if pending2:
            if in_zone(current_price, l3, trend):
                return cand(l3, "L3_ACTIVE")
            return _skip(pair, f"{trend} [L2_ACTIVE] — ціна поза зоною L3 ({l3['lo']:.5f}–{l3['hi']:.5f})")
        if in_zone(current_price, l2, trend):
            if not approach_ok(df5, l2, trend):
                return _skip(pair, f"{trend} [L2_ACTIVE] — у зоні L2, але немає підходу")
            return cand(l2, "L2_ACTIVE")
        return _skip(pair, f"{trend} [L2_ACTIVE] — чекаю дотику зони L2 ({l2['lo']:.5f}–{l2['hi']:.5f})")

    if series_state == "WAITING_L3":
        if time.time() - state.get(f"{pair}_waiting_l3_since", 0) > L3_WAIT_MIN * 60:
            state[f"{pair}_frozen_until"] = time.time() + FREEZE_MIN * 60
            state[f"{pair}_series_state"] = "SCANNING"
            state[f"{pair}_series_id"] = None
            return _skip(pair, f"{trend} — таймер Л3 вийшов, серія закрита")
        if zone_broken(l2, df5, trend):
            state[f"{pair}_frozen_until"] = time.time() + FREEZE_MIN * 60
            state[f"{pair}_series_state"] = "SCANNING"
            state[f"{pair}_series_id"] = None
            return _skip(pair, f"{trend} — Л2 пробито під час очікування Л3")
        if in_zone(current_price, l3, trend):
            return cand(l3, "L3_ACTIVE")
        return _skip(pair, f"{trend} [WAITING_L3] — ціна поза зоною L3 ({l3['lo']:.5f}–{l3['hi']:.5f})")

    if series_state == "L3_ACTIVE":
        if not _pending_for(state, pair, 3, series_id):
            state[f"{pair}_series_state"] = "SCANNING"
            return _skip(pair, f"{trend} [L3_ACTIVE] — немає угоди L3, стан скинуто")
        return _skip(pair, f"{trend} [L3_ACTIVE] — чекає результат POC")

    return _skip(pair, f"{trend} — невідомий стан {series_state}")


# ============================================================
# ЦИКЛ
# ============================================================
def run_cycle(state: dict, news_events: list = None) -> None:
    if news_events is None:
        news_events = fetch_high_impact_events()
    SCAN_LOG.clear()
    SCAN_STALE.clear()
    candidates = []
    for pair in PAIRS:
        try:
            c = evaluate_pair(pair, state, news_events)
            if c:
                candidates.append(c)
        except Exception as e:
            SCAN_LOG.append((pair.replace("=X", ""), f"ПОМИЛКА: {e}"))
        time.sleep(BETWEEN_PAIRS_SLEEP_SEC)

    ts = datetime.now(TZ).strftime("%H:%M")
    print(f"[скан {ts}] старт: {len(PAIRS)} пар")
    for clean, reason in SCAN_LOG:
        print(f"   {clean}: {reason}")
    print(f"[скан {ts}] готово | кандидатів: {len(candidates)}")
    feed_frozen_alert(state)

    candidates.sort(key=lambda c: c["score"], reverse=True)
    sent_count = 0
    now = time.time()
    for c in candidates:
        if sent_count >= MAX_SIGNALS_PER_RUN:
            break
        lvl = c["level"]
        pair = c["pair"]

        if lvl["level"] == 1 and l1_recent_count(state) >= MAX_L1_PER_HOUR:
            print(f"[ліміт] {pair}: L1 пропущено — ліміт {MAX_L1_PER_HOUR}/год")
            continue
        if LEVEL_REPEAT_MIN > 0:
            last_rep = state.get(f"{pair}_lvl{lvl['level']}_repeat_epoch", 0)
            if now - last_rep < LEVEL_REPEAT_MIN * 60:
                print(f"[ліміт] {pair}: L{lvl['level']} пропущено — повтор рівня < {LEVEL_REPEAT_MIN} хв")
                continue

        signal_id = uuid.uuid4().hex[:12]
        series_id = state.get(f"{pair}_series_id")
        if lvl["level"] == 1 or not series_id:
            series_id = f"{pair.replace('=X', '')}-{int(now)}"
            state[f"{pair}_series_id"] = series_id

        msg = format_signal(pair, c["trend"], c["entry"], lvl, c["breakout"], c["source"],
                            c["score"], c["er"], c.get("er5", 0.0), c.get("loc_dir", ""),
                            c.get("approach"))
        payload = {
            "ts": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "pair": pair.replace("=X", ""),
            "direction": c["trend"], "level": lvl["level"],
            "zone_lo": float(round(lvl["lo"], 5)), "zone_hi": float(round(lvl["hi"], 5)),
            "entry_price": float(round(c["entry"], 5)), "expiry_min": lvl["expiry_min"],
            "score": float(c["score"]), "strength_pct": c["strength_pct"],
            "er": float(c["er"]), "trend_source": c["source"],
            "atr_value": float(c.get("atr_value", 0.0)), "atr_ratio": float(c.get("atr_ratio", 1.0)),
            "strength_bucket": classify_strength(lvl["strength"]),
            "hour_utc": c.get("hour_utc", 0), "day_of_week": c.get("day_of_week", 0),
            "is_cpi_day": c.get("is_cpi_day", False),
            "signal_id": signal_id, "series_id": series_id,
            "sent_epoch": int(now), "message_id": ""}

        outbox_add(state, signal_id, payload)
        ok, meta = send_telegram_message(msg)
        outbox_set(state, signal_id, "SENT" if ok else "SEND_FAILED", meta)

        if ok and PIL_OK:
            try:
                img_bytes = render_signal_card(c["df5"], c["ladder"], c["entry"],
                                                c["trend"], lvl["level"], pair,
                                                c.get("approach"))
                if img_bytes:
                    send_telegram_photo(img_bytes, caption=f"{pair.replace('=X','')} · L{lvl['level']}")
            except Exception as e:
                print(f"[карта] {e}")

        if ok:
            payload["message_id"] = meta.get("message_id", "")
            state[f"{pair}_last_signal_epoch"] = now
            state[f"{pair}_l1_sent_epoch" if lvl["level"] == 1 else f"{pair}_lvl{lvl['level']}_repeat_epoch"] = now
            state[f"{pair}_lvl{lvl['level']}_repeat_epoch"] = now
            state[f"{pair}_series_state"] = c["next_state"]
            if c["next_state"] == "L2_ACTIVE":
                state[f"{pair}_series_started_at"] = now
            elif c["next_state"] == "WAITING_L3":
                state[f"{pair}_waiting_l3_since"] = now
            if lvl["is_poc"]:
                state[f"{pair}_done_sig"] = c["sig"]
            expiry_ts = now + lvl["expiry_min"] * 60
            state.setdefault("pending_outcomes", []).append({
                "pair": pair, "dir": c["trend"], "entry": c["entry"],
                "expiry_min": lvl["expiry_min"], "expiry_ts": expiry_ts,
                "due_ts": expiry_ts + OUTCOME_GRACE_SEC,
                "strength_pct": c["strength_pct"], "atr_ratio": c.get("atr_ratio", 1.0),
                "level": lvl["level"], "sig": c["sig"],
                "series_id": series_id, "signal_id": signal_id,
                "outcome_id": uuid.uuid4().hex[:12], "retries": 0})
            start_trajectory(state, c, signal_id)
            payload["sent"] = True
            payload["reason"] = "sent"
            journal_write(payload)
            sent_count += 1
        else:
            payload["sent"] = False
            payload["reason"] = "помилка надсилання"
            journal_write(payload)
        save_state(state)


# ============================================================
# ГОЛОВНИЙ ЦИКЛ (FIX 77)
# ============================================================
def main_loop() -> None:
    global _SLEEP_PRINT_TS, _WAS_ASLEEP
    state = load_state()
    startup_recovery(state)
    ensure_csv_columns(JOURNAL_FILE, JOURNAL_FIELDS)
    ensure_csv_columns(OUTCOMES_FILE, OUTCOME_FIELDS)
    ensure_csv_columns(TRAJECTORY_FILE, TRAJECTORY_FIELDS)
    config_sanity()
    print(f"[v32.1] старт | Pillow: {'OK' if PIL_OK else 'НІ (без карти)'} | "
          f"GitHub token: {'OK' if GITHUB_TOKEN else 'НІ (без синхронізації)'}")
    while True:
        try:
            process_outcomes(state)
            process_trajectory(state)
            if in_trading_window():
                if _WAS_ASLEEP:
                    print(f"[вікно] {datetime.now(TZ).strftime('%d.%m %H:%M')} — ринок відкрит, починаю сканування")
                    _WAS_ASLEEP = False
                news_events = fetch_high_impact_events()
                run_cycle(state, news_events)
                print(f"[цикл] {datetime.now(TZ).strftime('%H:%M')} OK | "
                      f"відкритих серій: {len(state.get('pending_outcomes', []))} | новин: {len(news_events)}")
                send_daily_news_calendar(state)
                news_health_alert(state)
            else:
                _WAS_ASLEEP = True
                if time.time() - _SLEEP_PRINT_TS > 1800:
                    print(f"[тиша] {datetime.now(TZ).strftime('%d.%m %H:%M')} — поза вікном 10:00–20:00, "
                          f"сплю; облік результатів триває")
                    _SLEEP_PRINT_TS = time.time()
            send_daily_report(state)
            send_weekly_tech_report(state)
            push_all_journals(state)
            save_state(state)
        except Exception as e:
            print(f"[Помилка] {e}")
        pending = bool(state.get("pending_outcomes") or state.get("pending_trajectory"))
        if in_trading_window():
            time.sleep(CHECK_INTERVAL_SEC)
        else:
            time.sleep(SLEEP_PENDING_SEC if pending else OUT_OF_WINDOW_SLEEP_SEC)


if __name__ == "__main__":
    if RUN_MODE == "loop":
        main_loop()
    else:
        state = load_state()
        startup_recovery(state)
        ensure_csv_columns(JOURNAL_FILE, JOURNAL_FIELDS)
        ensure_csv_columns(OUTCOMES_FILE, OUTCOME_FIELDS)
        ensure_csv_columns(TRAJECTORY_FILE, TRAJECTORY_FIELDS)
        config_sanity()
        process_outcomes(state)
        process_trajectory(state)
        if in_trading_window():
            run_cycle(state)
        send_daily_report(state)
        send_weekly_tech_report(state)
        save_state(state)
