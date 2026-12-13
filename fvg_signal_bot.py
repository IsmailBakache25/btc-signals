"""
بوت إشارات البيتكوين على تيليغرام - نسخة إسماعيل
BTC signal bot -> Telegram. Two strategies, same rules as the 2022-2026 backtest:

1) FVG + الترند (فريم 15 دقيقة)
   - FVG صاعد: قاع الشمعة 3 > قمة الشمعة 1، والسعر فوق EMA200  -> Buy Limit
   - FVG هابط: قمة الشمعة 3 < قاع الشمعة 1، والسعر تحت EMA200  -> Sell Limit
   - الوقف خلف الشمعة 1 | الهدف ضعف المخاطرة | صلاحية 4 ساعات

2) اختراق Donchian (فريم ساعة)
   - شراء: إغلاق ساعة فوق أعلى قمة لآخر 20 ساعة، والسعر فوق EMA200
   - بيع: إغلاق ساعة تحت أدنى قاع لآخر 20 ساعة، والسعر تحت EMA200
   - الدخول بسعر السوق | الوقف 2 x ATR(14)
   - الخروج: عند إغلاق ساعة تحت أدنى قاع لآخر 10 ساعات (أو فوق أعلى قمة للبيع)
     البوت يتابع الصفقة ويرسل لك رسالة الخروج.

لا يحتاج أي مكتبة إضافية (Python 3.8 أو أحدث فقط).

التشغيل:
  python fvg_signal_bot.py          -> يعمل باستمرار (على حاسوب)
  python fvg_signal_bot.py --once   -> فحص واحد ثم يخرج (للتشغيل المجاني على GitHub)
  python fvg_signal_bot.py --test   -> يرسل رسالة تجربة إلى تيليغرام
"""

import bisect
import json
import subprocess
import math
import random
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------- الإعدادات
def load_config():
    cfg = {}
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)

    def get(key, default):
        v = os.environ.get(key, "")
        return v if v != "" else cfg.get(key, default)

    return {
        "TELEGRAM_TOKEN": str(get("TELEGRAM_TOKEN", "")).strip(),
        "TELEGRAM_CHAT_ID": str(get("TELEGRAM_CHAT_ID", "")).strip(),
        "TELEGRAM_CHANNEL": str(get("TELEGRAM_CHANNEL", "")).strip(),
        "BALANCE": float(get("BALANCE", 50)),            # رصيدك بالدولار
        "RISK_PCT": float(get("RISK_PCT", 1.0)),         # المخاطرة لكل صفقة %
        "RR": float(get("RR", 2.0)),                     # FVG: العائد إلى المخاطرة
        "EMA_PERIOD": int(get("EMA_PERIOD", 200)),
        "MIN_GAP_PCT": float(get("MIN_GAP_PCT", 0.05)),  # FVG: أصغر فجوة % من السعر
        "WAIT_HOURS": float(get("WAIT_HOURS", 4)),       # FVG: صلاحية الإشارة
        "SKIP_WEEKENDS": str(get("SKIP_WEEKENDS", "true")).lower() == "true",  # FVG فقط
        # BTC M15 FVG back ON 2026-12-13 at Ismail's request, with a fixed 500$ stop / 1000$ target (5$ / 10$ at 0.01 lot).
        # Backtest 2022-2026 (limit at the gap edge, one trade at a time, 0.03% cost): ~41% win, +0.15R a trade, every year positive.
        "ENABLE_FVG": str(get("ENABLE_FVG", "true")).lower() == "true",
        "BTC_FVG_SL_USD": float(get("BTC_FVG_SL_USD", 500.0)),    # fixed stop in BTC price $ (0 = stop behind the gap, old rule)
        "BTC_FVG_TP_USD": float(get("BTC_FVG_TP_USD", 1000.0)),   # fixed target in BTC price $
        "ENABLE_DONCHIAN": str(get("ENABLE_DONCHIAN", "true")).lower() == "true",
        "DONCH_N": int(get("DONCH_N", 20)),
        "DONCH_EXIT_N": int(get("DONCH_EXIT_N", 10)),
        "DONCH_ATR_MULT": float(get("DONCH_ATR_MULT", 2.0)),
        "ENABLE_GOLD": str(get("ENABLE_GOLD", "true")).lower() == "true",
        "ENABLE_GOLD_BRK": str(get("ENABLE_GOLD_BRK", "true")).lower() == "true",
        # Bitcoin M5: SMC Order Block and breakout, two separate experimental signals (added 2026-12-11)
        "ENABLE_BTC_SMC": str(get("ENABLE_BTC_SMC", "true")).lower() == "true",
        "ENABLE_BTC_BRK": str(get("ENABLE_BTC_BRK", "true")).lower() == "true",
        # Gold M5 FVG alerts stopped on 2026-12-11 at Ismail's request (here and in the channel)
        "ENABLE_GOLD_FVG": str(get("ENABLE_GOLD_FVG", "false")).lower() == "true",
        "ENABLE_GOLD_SMC": str(get("ENABLE_GOLD_SMC", "true")).lower() == "true",
        "GOLD_SMC_SL": float(get("GOLD_SMC_SL", 5.0)),   # SMC: وقف ثابت بالدولار
        "GOLD_SMC_TPS": [float(x) for x in str(get("GOLD_SMC_TPS", "5,10,15")).split(",") if x.strip()],  # أهداف بالدولار (لا تُستعمل إذا GOLD_SMC_TP > 0)
        "GOLD_SMC_TP": float(get("GOLD_SMC_TP", 10.0)),   # SMC سكالبينغ: هدف ثابت 10$ (طلب إسماعيل 2026-12-11)، 0 = الأهداف حسب السيولة
        "TWELVEDATA_API_KEY": str(get("TWELVEDATA_API_KEY", "")).strip(),
        "GOLD_SL": float(get("GOLD_SL", 5.0)),           # وقف ثابت بالدولار
        "GOLD_TP": float(get("GOLD_TP", 10.0)),          # هدف ثابت بالدولار
        "GOLD_MIN_GAP_PCT": float(get("GOLD_MIN_GAP_PCT", 0.01)),
        "GOLD_WAIT_BARS": int(get("GOLD_WAIT_BARS", 48)),  # 48 x 5 دقائق = 4 ساعات
        "DONCH_MARKETS": [x.strip() for x in str(get("DONCH_MARKETS", "gold_d1h,eth_d1h")).split(",") if x.strip()],
        "MIN_LOT": float(get("MIN_LOT", 0.01)),          # أصغر لوت عند Exness
        "LOT_STEP": float(get("LOT_STEP", 0.01)),
        "STATE_FILE": str(get("STATE_FILE", os.path.join(HERE, "state.json"))),
    }


M5 = 5 * 60
M15 = 15 * 60
H1 = 60 * 60
ALGIERS = timezone(timedelta(hours=1))
UA = {"User-Agent": "btc-signal-bot/2.0"}


# ------------------------------------------------------------- البيانات
def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def candles_coinbase(gran, n_pages=2):
    """Coinbase BTC-USD candles, oldest -> newest. Each page = 300 bars."""
    out = {}
    end = int(time.time())
    for _ in range(n_pages):
        start = end - 300 * gran
        q = urllib.parse.urlencode({
            "granularity": gran,
            "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
        })
        rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?" + q)
        for t, low, high, op, cl, vol in rows:
            out[int(t)] = {"t": int(t), "o": float(op), "h": float(high), "l": float(low), "c": float(cl)}
        end = start
    return [out[k] for k in sorted(out)]


def candles_binance(gran):
    interval = {M5: "5m", M15: "15m", H1: "1h"}[gran]
    rows = http_json("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval="
                     + interval + "&limit=1000")
    return [{"t": int(k[0]) // 1000, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])}
            for k in rows]


def get_candles(gran, n_pages=2):
    for name, fn in (("Coinbase", lambda: candles_coinbase(gran, n_pages)), ("Binance", lambda: candles_binance(gran))):
        try:
            c = fn()
            if len(c) > 250:
                return name, c
        except Exception as e:  # noqa: BLE001
            print("data error from", name, ":", e)
    raise RuntimeError("no market data available")


def closed_only(candles, gran, now=None):
    now = now or time.time()
    return [c for c in candles if c["t"] + gran <= now]


# ------------------------------------------------------------- مؤشرات
def ema(values, period):
    """Same as pandas ewm(span=period, adjust=True)."""
    alpha = 2.0 / (period + 1.0)
    out, num, den = [], 0.0, 0.0
    for v in values:
        num = v + (1 - alpha) * num
        den = 1 + (1 - alpha) * den
        out.append(num / den)
    return out


def atr_wilder(c, n=14):
    """Same as pandas ewm(alpha=1/n, adjust=False) on true range."""
    out, prev = [], None
    for i, x in enumerate(c):
        if i == 0:
            tr = x["h"] - x["l"]
        else:
            pc = c[i - 1]["c"]
            tr = max(x["h"] - x["l"], abs(x["h"] - pc), abs(x["l"] - pc))
        prev = tr if prev is None else prev + (tr - prev) / n
        out.append(prev)
    return out


# ------------------------------------------------------------- استراتيجية 1: FVG
def find_signal(c, i, ema_vals, cfg):
    """FVG formed by bars i-2, i-1, i (bar i just closed)."""
    if i < 2:
        return None
    b1, b3 = c[i - 2], c[i]
    close = b3["c"]
    min_gap = close * cfg["MIN_GAP_PCT"] / 100.0
    side = None
    if b3["l"] > b1["h"] and (b3["l"] - b1["h"]) >= min_gap:
        side, entry, sl, gap = "BUY", b3["l"], b1["l"], (b1["h"], b3["l"])
    elif b3["h"] < b1["l"] and (b1["l"] - b3["h"]) >= min_gap:
        side, entry, sl, gap = "SELL", b3["h"], b1["h"], (b3["h"], b1["l"])
    if side is None:
        return None
    e = ema_vals[i]
    if side == "BUY" and close <= e:
        return None
    if side == "SELL" and close >= e:
        return None
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    sgn = 1 if side == "BUY" else -1
    tp = entry + sgn * cfg["RR"] * risk
    return {"side": side, "entry": entry, "sl": sl, "tp": tp, "risk": risk,
            "gap": gap, "ema": e, "close": close, "bar_t": b3["t"]}


# ------------------------------------------------------------- استراتيجية 2: Donchian
def donchian_entry(c, i, ema_vals, atr_vals, cfg):
    """Breakout on 1h bar i close. Returns 1 (buy), -1 (sell) or 0."""
    n = cfg["DONCH_N"]
    if i < n:
        return 0
    hi = max(x["h"] for x in c[i - n:i])
    lo = min(x["l"] for x in c[i - n:i])
    if c[i]["c"] > hi and c[i]["c"] > ema_vals[i]:
        return 1
    if c[i]["c"] < lo and c[i]["c"] < ema_vals[i]:
        return -1
    return 0


def donchian_exit_level(c, i, side, cfg):
    """Trailing exit level used for the close of bar i."""
    n = cfg["DONCH_EXIT_N"]
    window = c[max(0, i - n):i]
    return min(x["l"] for x in window) if side == 1 else max(x["h"] for x in window)


def donchian_step(c, i, pos, cfg):
    """Manage an open position on closed bar i.
    Returns (event, price): ('sl', price) / ('exit', price) / (None, None)."""
    side = pos["side"]
    if (side == 1 and c[i]["l"] <= pos["sl"]) or (side == -1 and c[i]["h"] >= pos["sl"]):
        return "sl", pos["sl"]
    lvl = donchian_exit_level(c, i, side, cfg)
    if (side == 1 and c[i]["c"] < lvl) or (side == -1 and c[i]["c"] > lvl):
        return "exit", c[i]["c"]
    return None, None


# ------------------------------------------------------------- استراتيجية 3: سكالبينج الذهب
M5 = 5 * 60


def gold_candles(cfg):
    """Twelve Data XAU/USD 5-minute candles (UTC), oldest -> newest. 1 API credit."""
    q = urllib.parse.urlencode({"symbol": "XAU/USD", "interval": "5min", "outputsize": 5000,
                                "timezone": "UTC", "order": "ASC", "apikey": cfg["TWELVEDATA_API_KEY"]})
    d = http_json("https://api.twelvedata.com/time_series?" + q, timeout=30)
    if d.get("status") != "ok":
        raise RuntimeError("Twelve Data: " + str(d.get("message", d))[:200])
    out = []
    for v in d["values"]:
        t = int(datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
        out.append({"t": t, "o": float(v["open"]), "h": float(v["high"]), "l": float(v["low"]), "c": float(v["close"])})
    return out


def hourly_from(c5):
    """Aggregate 5-minute bars into 1-hour bars keyed by hour start."""
    hours = {}
    for x in c5:
        k = x["t"] // H1 * H1
        b = hours.get(k)
        if b is None:
            hours[k] = {"t": k, "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"]}
        else:
            b["h"] = max(b["h"], x["h"]); b["l"] = min(b["l"], x["l"]); b["c"] = x["c"]
    return [hours[k] for k in sorted(hours)]


def gold_trend_state(h, cfg):
    """1h Donchian(20)+EMA200 trend: +1 after an up-breakout, -1 after a down-breakout.
    Returns {hour_start: state after that hour closed}."""
    ev = ema([x["c"] for x in h], cfg["EMA_PERIOD"])
    n, st, out = 20, 0, {}
    for i, x in enumerate(h):
        if i >= n:
            hi = max(y["h"] for y in h[i - n:i]); lo = min(y["l"] for y in h[i - n:i])
            if x["c"] > hi and x["c"] > ev[i]:
                st = 1
            elif x["c"] < lo and x["c"] < ev[i]:
                st = -1
        out[x["t"]] = st
    return out


def trend_at(state, t):
    """State of the last closed hour before the hour that contains t (carried over gaps)."""
    keys = state.get("_keys")
    if keys is None:
        keys = state["_keys"] = sorted(k for k in state if k != "_keys")
    j = bisect.bisect_right(keys, t // H1 * H1 - H1) - 1
    return state[keys[j]] if j >= 0 else 0


def gold_setup(c, i, ev, state, cfg):
    """FVG on 5m bars i-2..i, with M5 EMA200 and the 1h trend of the last closed hour."""
    if i < 2:
        return None
    b1, b3 = c[i - 2], c[i]
    min_gap = b3["c"] * cfg["GOLD_MIN_GAP_PCT"] / 100.0
    side = 0
    if b3["l"] > b1["h"] and b3["l"] - b1["h"] >= min_gap:
        side, entry = 1, b3["l"]
    elif b3["h"] < b1["l"] and b1["l"] - b3["h"] >= min_gap:
        side, entry = -1, b3["h"]
    if side == 0 or (b3["c"] - ev[i]) * side <= 0:
        return None
    trend = trend_at(state, b3["t"])
    if trend != side:
        return None
    return {"side": side, "entry": entry, "sl": entry - side * cfg["GOLD_SL"],
            "tp": entry + side * cfg["GOLD_TP"], "bar_t": b3["t"], "ema": ev[i]}


TIPS = [
    "ضع وقف الخسارة لحظة الدخول، ولا تحرّكه أبعد أبداً. الوقف يحمي رأس مالك.",
    "خسارة صفقة لا تعني أن الاستراتيجية فاشلة. الحكم يكون على عشرات الصفقات، لا على صفقة واحدة.",
    "لا تضاعف اللوت لتعويض خسارة سابقة. هذا أسرع طريق لخسارة الحساب.",
    "نسبة 1:2 تعني أنك تبقى رابحاً حتى لو نجحت 35% فقط من صفقاتك. المهم الانضباط.",
    "إن ابتعد السعر كثيراً عن نقطة الدخول قبل أن تدخل، اترك الصفقة. الدخول المتأخر يفسد النسبة.",
    "سجّل كل صفقة: لماذا دخلت، وأين الوقف، وكيف خرجت. هكذا تتعلم من أخطائك.",
    "تجنّب الدخول قبل الأخبار القوية وبعدها بـ30 دقيقة، فالحركة تصبح عشوائية.",
    "لا تفتح صفقات كثيرة في نفس الوقت. صفقة واحدة مدروسة أفضل من خمس متسرعة.",
    "التداول مع الاتجاه أسهل من عكسه. السعر فوق EMA200 = نبحث عن الشراء، وتحته = نبحث عن البيع.",
    "لا تغلق الصفقة الرابحة مبكراً بسبب الخوف، ولا تُبقي الخاسرة أملاً في الرجوع. اتبع الخطة.",
    "السبريد يكبر في الأخبار وفي الليل وفي الويكند. انتبه له، خصوصاً في الصفقات ذات الوقف الصغير.",
    "اختراق القمة يعني أن المشترين سيطروا. لكن ليس كل اختراق صادقاً، لذلك الوقف إجباري.",
    "الفجوة السعرية (FVG) منطقة تحرك فيها السعر بسرعة، وغالباً يرجع إليها قبل أن يكمل.",
    "التقلب (ATR) يقيس متوسط حركة الشمعة. الوقف الأصغر من التقلب يُضرب بسهولة من ضجيج السوق.",
]


def edu_lines(reasons):
    """Why this trade + one educational tip (same message for the channel)."""
    out = ["", "🔎 لماذا هذه الصفقة؟"] + ["• " + r for r in reasons]
    out += ["", "📚 نصيحة تعليمية: " + random.choice(TIPS)]
    return out


def risk_lines(loss_min_lot):
    """General risk advice for everyone who reads the signal (no personal balance)."""
    return ["💰 بأصغر لوت (0.01): الخسارة إن ضُرب الوقف ≈ {:.2f}$".format(loss_min_lot),
            "⚠️ ادخلوا بأقل لوت، ولا تخاطروا بأكثر من 1–2% من رأس المال في الصفقة. الحساب الصغير: الديمو أفضل."]


def gold_lot_lines(cfg):
    """Exness XAUUSDm: 1.00 lot = 100 oz, so 0.01 lot loses 1$ per 1$ move."""
    return risk_lines(cfg["GOLD_SL"] * 100.0 * cfg["MIN_LOT"])


def build_gold_message(s, cfg):
    buy = s["side"] == 1
    expires = local(s["bar_t"] + M5) + timedelta(minutes=5 * cfg["GOLD_WAIT_BARS"])
    lines = [
        "📌 الاستراتيجية: ذهب FVG سكالبينج (M5) 🧪 تجريبية",
        ("🟡🟢 ذهب: شراء معلّق (Buy Limit)" if buy else "🟡🔴 ذهب: بيع معلّق (Sell Limit)") + " | XAUUSD | M5",
        "🧪 الاختبار الواقعي لم يُظهر أفضلية واضحة. البوت يسجّل نتيجتها لنحكم بعد 50 صفقة. ادخلوا بأقل لوت.",
        "",
        "📍 الدخول: {:.2f}".format(s["entry"]),
        "🛑 الوقف: {:.2f}  (5$)".format(s["sl"]),
        "🎯 الهدف: {:.2f}  (10$ = 1:2)".format(s["tp"]),
        "⏳ صالحة حتى: " + expires.strftime("%H:%M") + " بتوقيت الجزائر، ثم ألغِ الأمر",
    ]
    lines += edu_lines([
        "تكوّنت فجوة سعرية (FVG): شمعة اندفاع قوية " + ("صاعدة" if buy else "هابطة") + " تركت منطقة لم يتداول فيها السعر.",
        "الاتجاه " + ("صاعد" if buy else "هابط") + ": السعر " + ("فوق" if buy else "تحت") + " EMA200 على 5 دقائق، وترند الساعة " + ("صاعد" if buy else "هابط") + " أيضاً.",
        "نضع أمراً معلّقاً عند حافة الفجوة، لندخل إذا رجع السعر إليها بسعر أفضل."])
    lines += [""] + gold_lot_lines(cfg)
    lines += ["", "⚠️ لا تأخذ هدفاً أصغر من 10$: في الاختبار، الهدف الصغير (3$) كان خاسراً.",
              "تحقق من أخبار أمريكا القوية (CPI / FOMC / NFP) خلال 30 دقيقة قبل الدخول.",
              "السعر من Twelve Data وقد يختلف قليلاً عن Exness. إشارة فنية فقط وليست نصيحة مالية، القرار لكل متداول."]
    return "\n".join(lines)


def check_gold(cfg, st):
    if not cfg["TWELVEDATA_API_KEY"]:
        print("gold: TWELVEDATA_API_KEY not set, skipped")
        return
    c = closed_only(gold_candles(cfg), M5)
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    state = gold_trend_state(hourly_from(c), cfg)
    last_done = st.get("last_gold_bar", 0)
    first = last_done == 0
    for i in range(max(2, len(c) - 6), len(c)):      # bars closed since the last run (runs every ~5-15 min)
        s = gold_setup(c, i, ev, state, cfg)
        if not s or s["bar_t"] <= last_done:
            continue
        st["last_gold_bar"] = s["bar_t"]
        if first or not cfg["ENABLE_GOLD_FVG"]:
            continue                                   # first run: do not send old setups / gold FVG alerts stopped
        later = c[i + 1:]
        touched = any((x["l"] <= s["entry"]) if s["side"] == 1 else (x["h"] >= s["entry"]) for x in later)
        if touched:
            print("gold setup already filled before the bot saw it, skipped", local(s["bar_t"]))
            continue
        msg = build_gold_message(s, cfg)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)
        add_track(st, "gold", s, M5, cfg["GOLD_WAIT_BARS"], cfg["GOLD_TP"] / cfg["GOLD_SL"], cfg["GOLD_SL"] * 100 * 0.01,
                  fvg_context(c, i, s["side"], ev))
    track_update(cfg, st, "gold", c, quiet=not cfg["ENABLE_GOLD_FVG"])   # trades still open: result logged, no alert
    if cfg["ENABLE_GOLD_BRK"]:
        try:
            check_gold_brk(cfg, st, c, ev)
        except Exception as e:  # noqa: BLE001
            print("Gold breakout error:", e)
    if cfg["ENABLE_GOLD_SMC"]:
        try:
            check_gold_smc(cfg, st, c)
        except Exception as e:  # noqa: BLE001
            print("Gold SMC error:", e)
    if first:
        st["last_gold_bar"] = max(st.get("last_gold_bar", 0), c[-1]["t"])
    print("Gold checked | last 5m bar {} | close {:.2f} | EMA {:.2f} | 1h trend {}".format(
        local(c[-1]["t"]).strftime("%Y-%m-%d %H:%M"), c[-1]["c"], ev[-1], trend_at(state, c[-1]["t"])))


# ------------------------------------------------------------- استراتيجية 4: Donchian ساعة على أسواق أخرى (Twelve Data)
MARKETS = {
    # key: (Twelve Data symbol, name, Exness symbol, decimals, contract size per 1.00 lot, expected win %)
    "gold_d1h": ("XAU/USD", "ذهب", "XAUUSDm", 2, 100.0, 34),
    "eth_d1h": ("ETH/USD", "إيثيريوم", "ETHUSDm", 2, 1.0, 30),
}


def td_hourly(cfg, symbol):
    q = urllib.parse.urlencode({"symbol": symbol, "interval": "1h", "outputsize": 600, "timezone": "UTC",
                                "order": "ASC", "apikey": cfg["TWELVEDATA_API_KEY"]})
    d = http_json("https://api.twelvedata.com/time_series?" + q, timeout=30)
    if d.get("status") != "ok":
        raise RuntimeError("Twelve Data: " + str(d.get("message", d))[:200])
    out = []
    for v in d["values"]:
        t = int(datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
        out.append({"t": t, "o": float(v["open"]), "h": float(v["high"]), "l": float(v["low"]), "c": float(v["close"])})
    return out


def check_gold_brk(cfg, st, c, ev):
    """Gold M5 breakout: close above the highest high (below the lowest low) of the previous 20 bars, with EMA200.
    Market entry, stop 3xATR(14), target 2x the stop. One trade at a time."""
    n = 20
    # Twelve Data keeps near-flat gold bars over the weekend; they would shrink ATR and the stop, so drop them (UTC Sat/Sun)
    c = [x for x in c if time.gmtime(x["t"]).tm_wday < 5]
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    a = atr_wilder(c)
    last_done = st.get("last_brk_bar", 0)
    first = last_done == 0
    busy = any(it["strat"] == "gold_brk" for it in st.get("tracked", []))
    for i in range(max(n + 1, len(c) - 3), len(c)):
        x = c[i]
        if x["t"] <= last_done:
            continue
        st["last_brk_bar"] = x["t"]
        hh = max(b["h"] for b in c[i - n:i]); ll = min(b["l"] for b in c[i - n:i])
        side = 1 if (x["c"] > hh and x["c"] > ev[i]) else -1 if (x["c"] < ll and x["c"] < ev[i]) else 0
        if side == 0 or first or busy:
            continue
        d = 3 * a[i]
        e = x["c"]
        s = {"side": side, "entry": e, "sl": e - side * d, "tp": e + side * 2 * d, "bar_t": x["t"]}
        buy = side == 1
        lines = ["📌 الاستراتيجية: ذهب اختراق M5 🧪 تجريبية",
                 ("🚀🟡 ذهب: اختراق صاعد: شراء الآن بسعر السوق" if buy else "🔻🟡 ذهب: اختراق هابط: بيع الآن بسعر السوق") + " | XAUUSD | M5",
                 "",
                 "📍 السعر الآن تقريباً: {:.2f}".format(e),
                 "🛑 الوقف: {:.2f}  (المسافة {:.2f}$ = 3×ATR)".format(s["sl"], d),
                 "🎯 الهدف: {:.2f}  ({:.2f}$ = 1:2)".format(s["tp"], 2 * d)]
        lines += edu_lines([
            "شمعة 5 دقائق أغلقت " + ("فوق أعلى قمة" if buy else "تحت أدنى قاع") + " لآخر 100 دقيقة: " + ("المشترون" if buy else "البائعون") + " سيطروا وكسروا النطاق.",
            "الصفقة مع الاتجاه: السعر " + ("فوق" if buy else "تحت") + " EMA200.",
            "الذهب هذه الأيام في سوق اتجاهات قوية، والاختراق مع الحركة نجح أكثر من الارتداد عكسها.",
            "الوقف 3×ATR بعيد عن ضجيج السوق، والهدف ضعف الوقف."])
        lines += [""] + mk_lot_lines(d, 100.0, cfg)
        lines += ["", "🧪 رابحة في آخر 3 أشهر (سوق اتجاهات قوية)، لكنها ضعيفة على 5 سنوات. البوت يسجّل نتيجتها.",
                  "السعر من Twelve Data وقد يختلف قليلاً عن Exness."] + FOOTER
        msg = "\n".join(lines)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)
        add_track(st, "gold_brk", s, M5, 1, 2.0, d * 100 * 0.01, fvg_context(c, i, side, ev))
        it = st["tracked"][-1]
        it["filled"] = True; it["fill_t"] = x["t"]; it["expire_t"] = x["t"] + 10 ** 9
        busy = True
    track_update(cfg, st, "gold_brk", c)


def swing_bias(h, k=3):
    """Higher-timeframe bias from market structure: +1 after a close above the last swing high,
    -1 after a close below the last swing low. Returns {bar_t: bias after that bar closed}."""
    hi = lo = None
    bias, out = 0, {}
    for i in range(len(h)):
        j = i - k
        if j - k >= 0:
            if all(h[j]["h"] >= h[m]["h"] for m in range(j - k, i + 1) if m != j):
                hi = h[j]["h"]
            if all(h[j]["l"] <= h[m]["l"] for m in range(j - k, i + 1) if m != j):
                lo = h[j]["l"]
        if hi is not None and h[i]["c"] > hi:
            bias, hi = 1, None
        elif lo is not None and h[i]["c"] < lo:
            bias, lo = -1, None
        out[h[i]["t"]] = bias
    return out


def smc_signals(c, htf, htf_gran, cfg, k=3, look=10, buf=0.1, wait=48, confirm_bars=6, min_rr=1.5,
                sessions=((7, 16),), sweep_n=1, tp_usd=None, sl_usd=None, tp_tiers=None):
    """Full SMC Order Block on closed bars c (oldest -> newest), all conditions:
    1. Higher-timeframe bias (structure of htf bars, last closed htf bar): trade only with it.
    2. Break of structure (BOS) on c: a bar CLOSES beyond the last swing high/low (pivot, k bars each side).
    3. Order Block: the last opposite candle before the leg that broke structure.
    4. Displacement: the leg leaves a Fair Value Gap (FVG) after the OB.
    5. Liquidity sweep: the leg's extreme took out an earlier swing low (buys) / high (sells).
    6. Discount / premium: the OB lies in the lower half (buys) / upper half (sells) of the leg's range.
    7. Unmitigated: price had not come back to the OB after the displacement.
    8. Confirmation: after price taps the OB, a candle closes in our direction beyond the previous candle
       (micro change of character) within confirm_bars; entry at that close. Never if the stop was touched.
    9. Target = liquidity: the high (low) of the leg; skipped if reward/risk < min_rr.
    10. Session: entries only in London / New York hours (UTC).
    Returns market-entry signals."""
    ab = atr_wilder(c)
    bias = swing_bias(htf, k)
    bkeys = sorted(bias)
    piv_hi, piv_lo = [], []
    hi = lo = None
    hi_i = lo_i = None
    used_hi = used_lo = True
    zones, out = [], []
    for i in range(2 * k + 1, len(c)):
        x = c[i]
        j = i - k
        if all(c[j]["h"] >= c[m]["h"] for m in range(j - k, i + 1) if m != j):
            hi, hi_i, used_hi = c[j]["h"], j, False
            piv_hi.append((j, c[j]["h"]))
        if all(c[j]["l"] <= c[m]["l"] for m in range(j - k, i + 1) if m != j):
            lo, lo_i, used_lo = c[j]["l"], j, False
            piv_lo.append((j, c[j]["l"]))
        # --- manage zones waiting for a tap / confirmation
        keep = []
        for z in zones:
            sd = z["side"]
            if (x["l"] <= z["sl"]) if sd == 1 else (x["h"] >= z["sl"]):
                continue                                    # OB failed
            if not z["tap"]:
                if i > z["expire"]:
                    continue
                if (x["l"] <= z["entry_edge"]) if sd == 1 else (x["h"] >= z["entry_edge"]):
                    z["tap"] = i
            if z["tap"]:
                prev = c[i - 1]
                ok = (x["c"] > x["o"] and x["c"] > prev["h"]) if sd == 1 else (x["c"] < x["o"] and x["c"] < prev["l"])
                hr = time.gmtime(x["t"] + (x["t"] - prev["t"])).tm_hour
                if ok and any(a0 <= hr < a1 for a0, a1 in sessions):
                    e = x["c"]
                    sl = z["sl"] if sl_usd is None else e - sd * sl_usd     # fixed stop in $ if asked
                    risk = (e - sl) * sd
                    tp = z["tp"] if tp_usd is None else e + sd * tp_usd     # fixed small target in $ if asked
                    if tp_tiers:                                             # $ target picked by the room to the liquidity
                        room = (z["tp"] - e) * sd
                        tp = e + sd * max([t for t in tp_tiers if t <= room] or [min(tp_tiers)])
                    if risk > 0 and (tp - e) * sd > 0 and (tp - e) * sd >= min_rr * risk:
                        out.append(dict(z, i=i, entry=e, sl=sl, tp=tp, risk=risk, rr=(tp - e) * sd / risk, bar_t=x["t"]))
                    continue
                if i - z["tap"] >= confirm_bars:
                    continue
            keep.append(z)
        zones = keep
        # --- new break of structure
        hb = bisect.bisect_right(bkeys, x["t"] - htf_gran) - 1   # last htf bar fully closed before this bar ends
        hbias = bias[bkeys[hb]] if hb >= 0 else 0
        for sd in (1, -1):
            lvl, used, pi = (hi, used_hi, hi_i) if sd == 1 else (lo, used_lo, lo_i)
            if lvl is None or used or (x["c"] - lvl) * sd <= 0:
                continue
            if sd == 1:
                used_hi = True
            else:
                used_lo = True
            if hbias != sd:
                continue
            seg = range(pi, i + 1)
            ext = min(seg, key=lambda m: c[m]["l"]) if sd == 1 else max(seg, key=lambda m: c[m]["h"])
            ob = None
            for m in range(ext, max(ext - look, 0), -1):
                if (c[m]["c"] < c[m]["o"]) if sd == 1 else (c[m]["c"] > c[m]["o"]):
                    ob = m
                    break
            if ob is None:
                continue
            zh, zl = c[ob]["h"], c[ob]["l"]
            edge = zh if sd == 1 else zl
            # 4. displacement: an FVG in the leg after the OB
            fvg = next((m for m in range(ob + 2, i + 1)
                        if ((c[m]["l"] > c[m - 2]["h"]) if sd == 1 else (c[m]["h"] < c[m - 2]["l"]))), None)
            if fvg is None:
                continue
            # 5. liquidity sweep: the extreme went beyond the last swing before it
            prior = [p for p in (piv_lo if sd == 1 else piv_hi) if p[0] < ext][-sweep_n:]
            xp = c[ext]["l"] if sd == 1 else c[ext]["h"]
            swept = [p for p in prior if (xp - p[1]) * sd < 0]
            if not swept:
                continue
            # 6. discount (buys) / premium (sells)
            leg_hi = max(c[m]["h"] for m in range(ob, i + 1)); leg_lo = min(c[m]["l"] for m in range(ob, i + 1))
            eq = (leg_hi + leg_lo) / 2
            if (edge - eq) * sd > 0:
                continue
            # 7. unmitigated since the displacement
            if any(((c[m]["l"] <= edge) if sd == 1 else (c[m]["h"] >= edge)) for m in range(fvg + 1, i + 1)):
                continue
            sl = zl - buf * ab[i] if sd == 1 else zh + buf * ab[i]
            tp = leg_hi if sd == 1 else leg_lo
            zones.append({"side": sd, "entry_edge": edge, "sl": sl, "tp": tp, "zone": (zl, zh), "level": lvl,
                          "ob_t": c[ob]["t"], "brk_i": i, "brk_t": x["t"], "expire": i + wait, "tap": None,
                          "swept": swept[-1][1]})
    return out


def check_gold_smc(cfg, st, c):
    """Gold M5 Order Block with all SMC conditions (H1 structure bias). Experimental, tracked. One trade at a time."""
    c = [x for x in c if time.gmtime(x["t"]).tm_wday < 5]       # drop flat weekend bars (as gold breakout)
    h = hourly_from(c)
    if h and h[-1]["t"] + H1 > c[-1]["t"] + M5:
        h = h[:-1]                                                # the current hour is not closed yet
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    last_done = st.get("last_smc_bar", 0)
    first = last_done == 0
    busy = any(it["strat"] == "gold_smc" for it in st.get("tracked", []))
    # relaxed at the user's request: sweep of any of the last 3 swings, 12 bars to confirm, OB valid 8 hours,
    # OB invalid 0.3 ATR behind it; scalping: fixed 5$ stop and fixed 10$ target (GOLD_SMC_TP=0 -> 5/10/15$ by liquidity)
    fixed_tp = cfg["GOLD_SMC_TP"] if cfg["GOLD_SMC_TP"] > 0 else None
    for s in smc_signals(c, h, H1, cfg, sweep_n=3, confirm_bars=12, wait=96, buf=0.3, min_rr=0.0,
                         sl_usd=cfg["GOLD_SMC_SL"], tp_usd=fixed_tp, tp_tiers=None if fixed_tp else cfg["GOLD_SMC_TPS"]):
        if s["bar_t"] <= last_done or s["i"] < len(c) - 3:
            continue
        st["last_smc_bar"] = s["bar_t"]
        if first or busy:
            continue
        buy = s["side"] == 1
        d = s["risk"]
        lines = ["📌 الاستراتيجية: ذهب SMC Order Block (M5 + اتجاه H1) 🧪 تجريبية",
                 ("🟡🟢 ذهب: شراء الآن بسعر السوق" if buy else "🟡🔴 ذهب: بيع الآن بسعر السوق") + " | XAUUSD | M5",
                 "",
                 "🧱 منطقة الـOB: {:.2f} – {:.2f}".format(s["zone"][0], s["zone"][1]),
                 "📍 السعر الآن تقريباً: {:.2f}".format(s["entry"]),
                 "🛑 الوقف: {:.2f}  ({:.0f}$)".format(s["sl"], d),
                 "🎯 الهدف: {:.2f}  ({:.0f}$ = 1:{:.0f}، {})".format(
                     s["tp"], abs(s["tp"] - s["entry"]), s["rr"], "هدف ثابت سكالبينغ" if fixed_tp else "حسب المسافة إلى السيولة")]
        lines += edu_lines([
            "اتجاه الساعة (H1) " + ("صاعد" if buy else "هابط") + " حسب بنية السوق، ونحن نتداول معه فقط.",
            "سحب السيولة: السعر كسر " + ("القاع السابق" if buy else "القمة السابقة") + " عند {:.2f} وضرب الوقوفات.".format(s["swept"]),
            "ثم اندفاع قوي ترك فجوة (FVG) وكسر البنية (BOS) " + ("فوق" if buy else "تحت") + " {:.2f}.".format(s["level"]),
            "الـOrder Block = آخر شمعة " + ("هابطة" if buy else "صاعدة") + " قبل الاندفاع، وهو في منطقة " + ("الخصم (النصف السفلي)" if buy else "العلاوة (النصف العلوي)") + " ولم يُلمس من قبل.",
            "السعر رجع إلى الـOB وظهر التأكيد: شمعة " + ("صاعدة أغلقت فوق" if buy else "هابطة أغلقت تحت") + " الشمعة السابقة."])
        lines += [""] + mk_lot_lines(d, 100.0, cfg)
        if s["rr"] < 1:
            lines += ["", "⚠️ الهدف أصغر من الوقف: تربح أغلب الصفقات، لكن خسارة واحدة تمحو أكثر من ربح صفقة."]
        lines += ["", "🧪 تجريبية: البوت يسجّل نتيجتها لنحكم بعد 50 صفقة.",
                  "السعر من Twelve Data وقد يختلف قليلاً عن Exness."] + FOOTER
        msg = "\n".join(lines)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)
        add_track(st, "gold_smc", s, M5, 1, s["rr"], d * 100 * 0.01, fvg_context(c, s["i"], s["side"], ev))
        it = st["tracked"][-1]
        it["filled"] = True; it["fill_t"] = s["bar_t"]; it["expire_t"] = s["bar_t"] + 10 ** 9
        busy = True
    if first and c:
        st["last_smc_bar"] = max(st.get("last_smc_bar", 0), c[-1]["t"])
    track_update(cfg, st, "gold_smc", c)


def check_btc_m5(cfg, st):
    """Bitcoin on 5 minutes: two separate experimental signals, each labelled with its own strategy.
    1) SMC Order Block (H1 structure, London + New York, target = liquidity with at least 1:1.5)
       backtest 2022-2026: about 2 signals a month, 44% win, +0.19R per trade, positive 2024-2026.
    2) Breakout (close beyond the 20-bar high/low + EMA200, stop 3xATR, target 1:2, weekdays only)
       backtest: about zero over 5 years, strong in the last 3 months (trending market)."""
    source, candles = get_candles(M5, n_pages=7)          # ~2100 bars = 7 days
    c = closed_only(candles, M5)
    if len(c) < 400:
        raise RuntimeError("not enough BTC M5 bars: %d" % len(c))
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    if cfg["ENABLE_BTC_SMC"] or any(it["strat"] == "btc_smc" for it in st.get("tracked", [])):
        btc_smc(cfg, st, c, ev, cfg["ENABLE_BTC_SMC"])
    if cfg["ENABLE_BTC_BRK"] or any(it["strat"] == "btc_brk" for it in st.get("tracked", [])):
        btc_brk(cfg, st, c, ev, cfg["ENABLE_BTC_BRK"])
    print("BTC M5 checked | {} | last bar {} | close {:,.0f}".format(source, local(c[-1]["t"]).strftime("%m-%d %H:%M"), c[-1]["c"]))


def btc_smc(cfg, st, c, ev, alerts):
    h = hourly_from(c)
    if h and h[-1]["t"] + H1 > c[-1]["t"] + M5:
        h = h[:-1]
    last_done = st.get("last_bsmc_bar", 0)
    first = last_done == 0
    busy = any(it["strat"] == "btc_smc" for it in st.get("tracked", []))
    for s in smc_signals(c, h, H1, cfg, sweep_n=3, confirm_bars=12, wait=96, buf=0.3, min_rr=1.5, sessions=((7, 16),)):
        if s["bar_t"] <= last_done or s["i"] < len(c) - 3:
            continue
        st["last_bsmc_bar"] = s["bar_t"]
        if first or busy or not alerts:
            continue
        buy = s["side"] == 1
        d = s["risk"]
        lines = ["📌 الاستراتيجية: بيتكوين SMC Order Block (M5 + اتجاه H1) 🧪 تجريبية",
                 ("🟢 بيتكوين: شراء الآن بسعر السوق" if buy else "🔴 بيتكوين: بيع الآن بسعر السوق") + " | BTCUSD | M5",
                 "",
                 "🧱 منطقة الـOB: {:,.0f} – {:,.0f}".format(s["zone"][0], s["zone"][1]),
                 "📍 السعر الآن تقريباً: {:,.0f}".format(s["entry"]),
                 "🛑 الوقف: {:,.0f}  (المسافة {:,.0f}$)".format(s["sl"], d),
                 "🎯 الهدف: {:,.0f}  (1:{:.1f}، عند السيولة)".format(s["tp"], s["rr"])]
        lines += edu_lines([
            "اتجاه الساعة (H1) " + ("صاعد" if buy else "هابط") + " حسب بنية السوق، ونحن نتداول معه فقط.",
            "سحب السيولة: السعر كسر " + ("القاع السابق" if buy else "القمة السابقة") + " عند {:,.0f} وضرب الوقوفات.".format(s["swept"]),
            "ثم اندفاع قوي ترك فجوة (FVG) وكسر البنية (BOS) " + ("فوق" if buy else "تحت") + " {:,.0f}.".format(s["level"]),
            "الـOrder Block = آخر شمعة " + ("هابطة" if buy else "صاعدة") + " قبل الاندفاع، في منطقة " + ("الخصم" if buy else "العلاوة") + " ولم يُلمس من قبل.",
            "السعر رجع إلى الـOB وظهر التأكيد، والهدف عند السيولة (" + ("القمة" if buy else "القاع") + " التي صنعها الاندفاع)."])
        lines += [""] + lot_lines(d, cfg)
        lines += ["", "🧪 تجريبية: في اختبار 2022–2026 أعطت حوالي صفقتين في الشهر، ونجحت 44% منها. البوت يسجّل النتائج."] + FOOTER
        msg = "\n".join(lines)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)
        add_track(st, "btc_smc", s, M5, 1, s["rr"], d * 0.01, fvg_context(c, s["i"], s["side"], ev))
        it = st["tracked"][-1]
        it["filled"] = True; it["fill_t"] = s["bar_t"]; it["expire_t"] = s["bar_t"] + 10 ** 9
        busy = True
    if first and c:
        st["last_bsmc_bar"] = max(st.get("last_bsmc_bar", 0), c[-1]["t"])
    track_update(cfg, st, "btc_smc", c, quiet=not alerts)


def btc_brk(cfg, st, c, ev, alerts):
    n = 20
    a = atr_wilder(c)
    last_done = st.get("last_bbrk_bar", 0)
    first = last_done == 0
    busy = any(it["strat"] == "btc_brk" for it in st.get("tracked", []))
    for i in range(max(n + 1, len(c) - 3), len(c)):
        x = c[i]
        if x["t"] <= last_done:
            continue
        st["last_bbrk_bar"] = x["t"]
        hh = max(b["h"] for b in c[i - n:i]); ll = min(b["l"] for b in c[i - n:i])
        side = 1 if (x["c"] > hh and x["c"] > ev[i]) else -1 if (x["c"] < ll and x["c"] < ev[i]) else 0
        if side == 0 or first or busy or not alerts or time.gmtime(x["t"]).tm_wday >= 5:
            continue
        d = 3 * a[i]
        e = x["c"]
        s = {"side": side, "entry": e, "sl": e - side * d, "tp": e + side * 2 * d, "bar_t": x["t"]}
        buy = side == 1
        lines = ["📌 الاستراتيجية: بيتكوين اختراق M5 🧪 تجريبية",
                 ("🚀 بيتكوين: اختراق صاعد: شراء الآن بسعر السوق" if buy else "🔻 بيتكوين: اختراق هابط: بيع الآن بسعر السوق") + " | BTCUSD | M5",
                 "",
                 "📍 السعر الآن تقريباً: {:,.0f}".format(e),
                 "🛑 الوقف: {:,.0f}  (المسافة {:,.0f}$ = 3×ATR)".format(s["sl"], d),
                 "🎯 الهدف: {:,.0f}  ({:,.0f}$ = 1:2)".format(s["tp"], 2 * d)]
        lines += edu_lines([
            "شمعة 5 دقائق أغلقت " + ("فوق أعلى قمة" if buy else "تحت أدنى قاع") + " لآخر 100 دقيقة: " + ("المشترون" if buy else "البائعون") + " كسروا النطاق.",
            "الصفقة مع الاتجاه: السعر " + ("فوق" if buy else "تحت") + " EMA200.",
            "البيتكوين هذه الأيام في سوق اتجاهات قوية، والاختراق مع الحركة نجح أكثر من الارتداد عكسها.",
            "الوقف 3×ATR بعيد عن ضجيج السوق، والهدف ضعف الوقف."])
        lines += [""] + lot_lines(d, cfg)
        lines += ["", "🧪 تجريبية: رابحة في آخر 3 أشهر، لكن بلا أفضلية على 5 سنوات. البوت يسجّل النتائج."] + FOOTER
        msg = "\n".join(lines)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)
        add_track(st, "btc_brk", s, M5, 1, 2.0, d * 0.01, fvg_context(c, i, side, ev))
        it = st["tracked"][-1]
        it["filled"] = True; it["fill_t"] = x["t"]; it["expire_t"] = x["t"] + 10 ** 9
        busy = True
    track_update(cfg, st, "btc_brk", c, quiet=not alerts)


def mk_lot_lines(risk, contract, cfg):
    return risk_lines(risk * contract * cfg["MIN_LOT"])


def check_markets(cfg, st):
    if not cfg["TWELVEDATA_API_KEY"]:
        return
    now = time.time()
    hour = int(now // H1)
    for key, (sym, name, exsym, dec, contract, exp_win) in MARKETS.items():
        if key not in cfg["DONCH_MARKETS"]:
            continue
        ms = st.setdefault("mk", {}).setdefault(key, {})
        if ms.get("fetched_h", 0) >= hour or now - hour * H1 < 90:
            continue                                   # only once per hour, 90 s after the hourly close
        c = closed_only(td_hourly(cfg, sym), H1)
        ms["fetched_h"] = hour
        ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
        av = atr_wilder(c, 14)
        if "donch_last_t" not in ms:
            ms["donch_last_t"] = c[-1]["t"]; ms["donch_pos"] = None
            print(name, "Donchian initialised at", local(c[-1]["t"]))
            continue
        start_t = max(ms["donch_last_t"], c[-1]["t"] - 24 * H1)
        f = "{:,.%df}" % dec

        def notify(kind, payload, key=key, name=name, exsym=exsym, contract=contract, exp_win=exp_win, f=f):
            if kind == "open":
                pos, lvl = payload
                buy = pos["side"] == 1
                lines = ["📌 الاستراتيجية: " + NAMES[key] + " (H1)",
                         ("🚀 " if buy else "🔻 ") + name + ": اختراق " + ("صاعد: شراء الآن" if buy else "هابط: بيع الآن")
                         + " بسعر السوق | Donchian | " + exsym + " | H1", "",
                         "📍 السعر الآن تقريباً: " + f.format(pos["entry"]),
                         "🛑 الوقف: " + f.format(pos["sl"]) + "  (المسافة " + f.format(pos["risk"]) + " = 2×ATR)",
                         "🎯 لا يوجد هدف ثابت. سيرسل البوت رسالة الخروج عندما تُغلق شمعة ساعة "
                         + ("تحت أدنى قاع" if buy else "فوق أعلى قمة") + " لآخر 10 ساعات (الآن: " + f.format(lvl) + ")."]
                lines += edu_lines([
                "السعر أغلق " + ("فوق أعلى قمة" if buy else "تحت أدنى قاع") + " لآخر 20 ساعة (قناة Donchian): بداية اتجاه " + ("صاعد" if buy else "هابط") + " محتملة.",
                "الصفقة مع الاتجاه الكبير: السعر " + ("فوق" if buy else "تحت") + " EMA200 على فريم الساعة.",
                "هذه الاستراتيجية صمدت في اختبار 5 سنوات: تخسر صفقات صغيرة كثيرة، وتربح صفقات قليلة كبيرة."]) + [""]
                lines += mk_lot_lines(pos["risk"], contract, cfg)
                lines += ["", "ℹ️ هذه الاستراتيجية تربح حوالي {}% من الصفقات، لكن الرابحة أكبر بكثير. لا تغلق مبكراً.".format(exp_win)]
                lines += FOOTER
                msg = "\n".join(lines)
            else:
                pos, event, price, t = payload
                r = pos["side"] * (price - pos["entry"]) / pos["risk"]
                usd = r * pos["risk"] * contract * 0.01
                log_result(key, pos["side"], pos["entry"], pos["sl"], None, "win" if r > 0 else "loss", r, usd, t)
                kind_ = "شراء" if pos["side"] == 1 else "بيع"
                if event == "sl":
                    head = "🛑 صفقة " + name + " (" + kind_ + " من " + f.format(pos["entry"]) + ") وصلت إلى الوقف " + f.format(price)
                else:
                    head = "🔔 أغلق صفقة " + name + " الآن (" + kind_ + " من " + f.format(pos["entry"]) + "). السعر ≈ " + f.format(price)
                msg = "📌 الاستراتيجية: " + NAMES[key] + "\n" + head + "\nالنتيجة التقريبية: {:+.1f}R ≈ {:+.2f}$ بلوت 0.01\n".format(r, usd) + tally_line(key)
                print(msg)
                send_telegram(cfg, msg, ("🔔 " + NAMES[key] + ": أغلقوا الصفقة الآن.\n" if event != "sl" else "") + short_result(NAMES[key], pos["side"], pos["entry"], usd, f))
                return
            nb = news_block(st)
            if nb:
                msg += "\n\n" + NEWS_LINE.format(nb)
            print(msg)
            send_telegram(cfg, msg)

        pos = donchian_process(c, ev, av, cfg, ms, start_t, notify)
        print("{} Donchian checked | last 1h bar {} | close {} | position {}".format(
            name, local(c[-1]["t"]).strftime("%Y-%m-%d %H:%M"), f.format(c[-1]["c"]),
            "none" if not pos else ("BUY" if pos["side"] == 1 else "SELL") + " from " + f.format(pos["entry"])))
        time.sleep(8)                                  # Twelve Data free plan: max 8 requests per minute


# ------------------------------------------------------------- اللوت
def lot_size(risk_price, cfg):
    """Exness BTCUSDm: 1.00 lot = 1 BTC, so loss = lot * price distance."""
    risk_money = cfg["BALANCE"] * cfg["RISK_PCT"] / 100.0
    step = cfg["LOT_STEP"]
    lots = math.floor((risk_money / risk_price) / step) * step
    min_risk = cfg["MIN_LOT"] * risk_price
    return round(lots, 2), risk_money, min_risk


def lot_lines(risk, cfg):
    return risk_lines(risk * cfg["MIN_LOT"])


# ------------------------------------------------------------- تيليغرام
def _tg_send(cfg, chat_id, text):
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    url = "https://api.telegram.org/bot{}/sendMessage".format(cfg["TELEGRAM_TOKEN"])
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
            return r.status == 200
    except Exception as e:  # noqa: BLE001
        print("telegram error ({}):".format("channel" if chat_id != cfg["TELEGRAM_CHAT_ID"] else "private"), e)
        return False


def channel_text(text):
    return text


TRAINING_LINE = ("🎓 البوت في طور التدريب: يجرّب الاستراتيجيات، ويتعلّم من كل صفقة، ويصحّح أخطاءه ويتطوّر باستمرار. "
                 "ادخلوا بأقل لوت أو على حساب ديمو.")


def send_telegram(cfg, text, chan=None):
    """text goes to Ismail. The channel gets `chan` (None = same text, "" = nothing)."""
    if not cfg["TELEGRAM_TOKEN"] or not cfg["TELEGRAM_CHAT_ID"]:
        print("[telegram not configured]\n" + text)
        return False
    if "🔎 لماذا هذه الصفقة؟" in text:            # entry signals: say the bot is in training
        first, _, rest = text.partition("\n")
        text = first + "\n" + TRAINING_LINE + "\n" + rest
    ok = _tg_send(cfg, cfg["TELEGRAM_CHAT_ID"], text)
    ctext = channel_text(text) if chan is None else chan
    if ctext:
        for ch in [x.strip() for x in cfg.get("TELEGRAM_CHANNEL", "").split(",") if x.strip()]:
            _tg_send(cfg, ch, ctext)
    return ok


def short_result(name, side, entry, usd, f="{:.2f}"):
    """Short result for the channel: how much the trade made or lost at the smallest lot."""
    kind = "شراء" if side == 1 else "بيع"
    if usd > 0:
        return "✅ {}: صفقة {} من {} أُغلقت على ربح ≈ +{:.2f}$ بأصغر لوت (0.01) 🎯".format(name, kind, f.format(entry), usd)
    return ""                                   # losses are not posted in the channel (Ismail's choice)


# ------------------------------------------------------------- فلتر الأخبار
NEWS_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
NEWS_FALLBACK = [(1796842800, "FOMC Statement")]          # 2026-12-09 19:00 UTC


def news_events(st):
    """High-impact USD events this week (ForexFactory calendar), cached for 6 hours."""
    nw = st.get("news", {})
    if time.time() - nw.get("fetched", 0) > 6 * 3600:
        try:
            req = urllib.request.Request(NEWS_URL, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode())
            ev = []
            for x in data:
                if x.get("country") == "USD" and x.get("impact") == "High":
                    try:
                        ev.append([int(datetime.fromisoformat(x["date"]).timestamp()), x.get("title", "")])
                    except Exception:  # noqa: BLE001
                        pass
            nw = {"fetched": time.time(), "events": ev}
            print("news: {} high-impact USD events this week".format(len(ev)))
        except Exception as e:  # noqa: BLE001
            print("news calendar error:", e)
            nw = {"fetched": time.time() - 5 * 3600, "events": nw.get("events", [])}   # retry in ~1 hour
        st["news"] = nw
    return [tuple(x) for x in nw.get("events", [])] + NEWS_FALLBACK


def news_block(st, t=None, minutes=30):
    """Title and local time of a strong US news event within +-30 minutes of t (default: now), else None."""
    t = time.time() if t is None else t
    for ts, title in news_events(st):
        if abs(ts - t) <= minutes * 60:
            return "{} ({} بتوقيت الجزائر)".format(title, local(ts).strftime("%H:%M"))
    return None


NEWS_LINE = "📰 تنبيه: خبر أمريكي قوي قريب: {}. الحركة وقت الأخبار سريعة وعنيفة في الاتجاهين، والسبريد يكبر. التزموا بالوقف وبأقل لوت."

NEWS_AR = {"CPI": "التضخم CPI", "Core CPI": "التضخم الأساسي", "FOMC": "الفيدرالي FOMC", "Federal Funds Rate": "قرار الفائدة الأمريكية",
           "Non-Farm": "الوظائف NFP", "Unemployment": "البطالة", "PPI": "أسعار المنتجين PPI", "GDP": "الناتج المحلي GDP",
           "Retail Sales": "مبيعات التجزئة", "Press Conference": "المؤتمر الصحفي", "Powell": "خطاب باول", "PCE": "التضخم PCE"}


def news_title(title):
    for k, v in NEWS_AR.items():
        if k in title:
            return v + " (" + title + ")"
    return title


def maybe_news(cfg, st):
    """Morning list of today's strong US news (from 08:00 Algiers), and a reminder 30 minutes before each one."""
    now = time.time()
    evs = sorted(set(news_events(st)))
    today = local(now).date()
    if local(now).hour >= 8 and st.get("news_digest") != str(today):
        st["news_digest"] = str(today)
        todays = [(ts, t) for ts, t in evs if local(ts).date() == today and ts > now]
        if todays:
            lines = ["📰 أخبار أمريكا القوية اليوم (بتوقيت الجزائر):", ""]
            lines += ["🕐 {}  {}".format(local(ts).strftime("%H:%M"), news_title(t)) for ts, t in todays]
            lines += ["", "💡 وقت الخبر: الحركة عنيفة والسبريد يكبر. الوقف إجباري، وأقل لوت."]
            send_telegram(cfg, "\n".join(lines))
    done = st.setdefault("news_reminded", [])
    soon = [(ts, t) for ts, t in evs if 0 < ts - now <= 30 * 60 and ts not in done]
    if soon:
        ts0 = soon[0][0]
        group = [t for ts, t in soon if ts == ts0]
        send_telegram(cfg, "⏰ بعد {} دقيقة تقريباً ({} بتوقيت الجزائر): {}\nاستعدوا: حركة قوية متوقعة. لا تنسوا الوقف.".format(
            int((ts0 - now) // 60), local(ts0).strftime("%H:%M"), "، ".join(news_title(t) for t in group)))
        done.append(ts0)
        st["news_reminded"] = done[-50:]


def fmt(p):
    return "{:,.0f}".format(p)


def local(ts):
    return datetime.fromtimestamp(ts, ALGIERS)


FOOTER = ["",
          "تحقق من أخبار أمريكا القوية (CPI / FOMC / NFP) خلال 30 دقيقة قبل الدخول.",
          "إشارة فنية فقط وليست نصيحة مالية، القرار لكل متداول. ضع الوقف مع الدخول دائماً."]


def build_message(s, cfg, source):
    bar_close = local(s["bar_t"] + M15)
    expires = bar_close + timedelta(hours=cfg["WAIT_HOURS"])
    head = "🟢 إشارة شراء (Buy Limit)" if s["side"] == "BUY" else "🔴 إشارة بيع (Sell Limit)"
    lines = [
        "📌 الاستراتيجية: بيتكوين FVG (M15) 🧪 تجريبية",
        head + " | FVG | BTCUSD | M15",
        ("🧪 تجريبية: في اختبار 5 سنوات ربحت حوالي 41% من الصفقات بنسبة 1:2. البوت يسجّل نتيجتها لنحكم بعد 50 صفقة. ادخلوا بأقل لوت."
         if cfg["BTC_FVG_SL_USD"] > 0 else
         "🧪 تجريبية: الاختبار الواقعي لم يُظهر أفضلية واضحة. البوت يسجّل نتيجتها لنحكم بعد 50 صفقة. ادخلوا بأقل لوت."),
        "",
        "📍 الدخول: " + fmt(s["entry"]),
        "🛑 الوقف: " + fmt(s["sl"]) + "  (المسافة " + fmt(s["risk"]) + "$)",
        "🎯 الهدف: " + fmt(s["tp"]) + "  (1:" + "{:g}".format(abs(s["tp"] - s["entry"]) / s["risk"]) + ")",
        "⏳ صالحة حتى: " + expires.strftime("%H:%M") + " بتوقيت الجزائر، ثم ألغِ الأمر",
    ]
    buy = s["side"] == "BUY"
    lines += edu_lines([
        "تكوّنت فجوة سعرية (FVG) بين " + fmt(s["gap"][0]) + " و" + fmt(s["gap"][1]) + " بعد شمعة اندفاع " + ("صاعدة" if buy else "هابطة") + " قوية.",
        "الاتجاه " + ("صاعد" if buy else "هابط") + ": السعر " + ("فوق" if buy else "تحت") + " EMA200 (" + fmt(s["ema"]) + ") على 15 دقيقة.",
        ("وقف ثابت " + fmt(s["risk"]) + "$ وهدف " + fmt(abs(s["tp"] - s["entry"])) + "$ من سعر الدخول (سكالبينغ بنسبة 1:2)."
         if cfg["BTC_FVG_SL_USD"] > 0 else "الوقف وراء الفجوة: إن رجع السعر إلى هناك فالفكرة فشلت.")])
    lines += [""] + lot_lines(s["risk"], cfg)
    if bar_close.weekday() >= 5:
        lines.append("⚠️ ويكند: السيولة ضعيفة والإشارات أقل موثوقية.")
    lines += FOOTER + ["السعر من " + source + " وقد يختلف قليلاً عن Exness."]
    return "\n".join(lines)


def build_donch_entry(pos, exit_lvl, cfg, source):
    buy = pos["side"] == 1
    head = "🚀 اختراق صاعد: شراء الآن بسعر السوق" if buy else "🔻 اختراق هابط: بيع الآن بسعر السوق"
    lines = [
        "📌 الاستراتيجية: بيتكوين Donchian (H1)",
        head + " | Donchian | BTCUSD | H1",
        "",
        "📍 السعر الآن تقريباً: " + fmt(pos["entry"]),
        "🛑 الوقف: " + fmt(pos["sl"]) + "  (المسافة " + fmt(pos["risk"]) + "$ = 2×ATR)",
        "🎯 لا يوجد هدف ثابت. البوت يتابع الصفقة ويرسل رسالة الخروج عندما تُغلق شمعة ساعة "
        + ("تحت أدنى قاع" if buy else "فوق أعلى قمة") + " لآخر 10 ساعات (الآن: " + fmt(exit_lvl) + ").",
        "   هذا المستوى يتحرك مع السعر، فاترك الربح يكبر ولا تغلق مبكراً.",
    ]
    lines += edu_lines([
        "السعر أغلق " + ("فوق أعلى قمة" if buy else "تحت أدنى قاع") + " لآخر 20 ساعة (قناة Donchian): بداية اتجاه " + ("صاعد" if buy else "هابط") + " محتملة.",
        "الصفقة مع الاتجاه الكبير: السعر " + ("فوق" if buy else "تحت") + " EMA200 على فريم الساعة.",
        "هذه الاستراتيجية صمدت في اختبار 5 سنوات: تخسر صفقات صغيرة كثيرة، وتربح صفقات قليلة كبيرة."]) + [""]
    lines += lot_lines(pos["risk"], cfg)
    if local(pos["bar_t"] + H1).weekday() >= 5:
        lines.append("⚠️ ويكند: السيولة ضعيفة والإشارات أقل موثوقية.")
    lines += ["", "ℹ️ هذه الاستراتيجية تربح حوالي 31% من الصفقات فقط، لكن الصفقات الرابحة أكبر بكثير."]
    lines += FOOTER + ["السعر من " + source + " وقد يختلف قليلاً عن Exness."]
    return "\n".join(lines)


def build_donch_close(pos, event, price):
    sgn = pos["side"]
    r = sgn * (price - pos["entry"]) / pos["risk"]
    kind = "شراء" if sgn == 1 else "بيع"
    if event == "sl":
        head = "🛑 صفقة الاختراق (" + kind + " من " + fmt(pos["entry"]) + ") وصلت إلى الوقف " + fmt(price)
        tail = "إن كان الوقف موضوعاً فقد أُغلقت تلقائياً. إن لم يكن، أغلقها الآن."
    else:
        head = "🔔 أغلق صفقة الاختراق الآن (" + kind + " من " + fmt(pos["entry"]) + ")"
        tail = "شمعة الساعة أغلقت " + ("تحت" if sgn == 1 else "فوق") + " مستوى الخروج. السعر الآن ≈ " + fmt(price)
    return "\n".join(["📌 الاستراتيجية: بيتكوين Donchian", head, tail, "النتيجة التقريبية: {:+.1f}R (قبل السبريد)".format(r)])


# ------------------------------------------------------------- الحالة
def load_state(cfg):
    try:
        with open(cfg["STATE_FILE"], encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {"last_signal_bar": 0}


def save_state(cfg, st):
    with open(cfg["STATE_FILE"], "w", encoding="utf-8") as f:
        json.dump(st, f)


# ------------------------------------------------------------- تسجيل النتائج والتقرير الأسبوعي
RESULTS_FILE = os.path.join(HERE, "results.csv")
NAMES = {"btc_smc": "بيتكوين SMC Order Block", "btc_brk": "بيتكوين اختراق M5", "gold_smc": "ذهب SMC Order Block", "gold_brk": "ذهب اختراق M5", "gold": "ذهب FVG M5", "btc_fvg": "بيتكوين FVG", "btc_donch": "بيتكوين Donchian",
         "gold_d1h": "ذهب Donchian", "eth_d1h": "إيثيريوم Donchian"}
EXPECTED_WIN = {"btc_smc": 44, "btc_brk": 35, "gold_smc": 40, "gold_brk": 34, "gold": 35, "btc_fvg": 35, "btc_donch": 31, "gold_d1h": 34, "eth_d1h": 30}


CTX_KEYS = ["hour", "weekday", "session", "sweep", "disp_atr", "gap_atr", "ema_dist_atr",
            "pd_pos", "ema_slope", "atr", "bars_to_fill", "mfe_R", "mae_R"]


def fvg_context(c, i, side, ev):
    """Market conditions at the moment of an FVG signal (bar i just closed). Used later to learn why trades win or lose."""
    sd = side if isinstance(side, int) else (1 if side == "BUY" else -1)
    a = atr_wilder(c[max(0, i - 300):i + 1])[-1]
    t = local(c[i]["t"] + (c[i]["t"] - c[i - 1]["t"]))
    h = t.hour
    session = "asia" if h < 9 else "london" if h < 14 else "newyork" if h < 19 else "late"
    # liquidity sweep: in the last 6 bars, a bar broke the 50-bar low (buy) / high (sell) and closed back inside
    sweep = 0
    for j in range(max(51, i - 6), i + 1):
        lo = min(x["l"] for x in c[j - 50:j]); hi = max(x["h"] for x in c[j - 50:j])
        if (sd == 1 and c[j]["l"] < lo and c[j]["c"] > lo) or (sd == -1 and c[j]["h"] > hi and c[j]["c"] < hi):
            sweep = 1
            break
    b1, b2, b3 = c[i - 2], c[i - 1], c[i]
    gap = (b3["l"] - b1["h"]) if sd == 1 else (b1["l"] - b3["h"])
    win = c[max(0, i - 50):i + 1]
    lo, hi = min(x["l"] for x in win), max(x["h"] for x in win)
    entry = b3["l"] if sd == 1 else b3["h"]
    return {"hour": h, "weekday": t.weekday(), "session": session, "sweep": sweep,
            "disp_atr": round((b2["h"] - b2["l"]) / a, 2) if a else "",
            "gap_atr": round(gap / a, 2) if a else "",
            "ema_dist_atr": round(sd * (b3["c"] - ev[i]) / a, 2) if a else "",
            "pd_pos": round((entry - lo) / (hi - lo), 2) if hi > lo else "",
            "ema_slope": round(sd * (ev[i] - ev[i - 20]) / a, 2) if a and i >= 20 else "",
            "atr": round(a, 2)}


def add_track(st, strat, s, gran, wait_bars, rr, usd_per_r, ctx=None):
    st.setdefault("tracked", []).append({"ctx": ctx or {}, "gran": gran,
        "strat": strat, "side": s["side"] if isinstance(s["side"], int) else (1 if s["side"] == "BUY" else -1),
        "entry": s["entry"], "sl": s["sl"], "tp": s["tp"], "bar_t": s["bar_t"], "last_t": s["bar_t"],
        "expire_t": s["bar_t"] + wait_bars * gran, "filled": False, "rr": rr, "usd": usd_per_r})


def log_result(strat, side, entry, sl, tp, result, r, usd, t, ctx=None):
    new = not os.path.exists(RESULTS_FILE)
    ctx = ctx or {}
    with open(RESULTS_FILE, "a", encoding="utf-8") as f:
        if new:
            f.write("time_algiers,strategy,side,entry,sl,tp,result,R,usd_at_0.01_lot," + ",".join(CTX_KEYS) + "\n")
        f.write("{},{},{},{:.2f},{:.2f},{},{},{:.2f},{:.2f},{}\n".format(
            local(t).strftime("%Y-%m-%d %H:%M"), strat, "BUY" if side == 1 else "SELL",
            entry, sl, "" if tp is None else "{:.2f}".format(tp), result, r, usd,
            ",".join(str(ctx.get(k, "")) for k in CTX_KEYS)))


def read_results():
    rows = []
    if not os.path.exists(RESULTS_FILE):
        return rows
    with open(RESULTS_FILE, encoding="utf-8") as f:
        next(f, None)
        for line in f:
            p = line.strip().split(",")
            if len(p) >= 9:
                rows.append({"time": p[0], "strat": p[1], "result": p[6], "R": float(p[7]), "usd": float(p[8])})
    return rows


def tally_line(strat):
    rows = [x for x in read_results() if x["strat"] == strat and x["result"] != "expired"]
    if not rows:
        return ""
    w = sum(1 for x in rows if x["R"] > 0)
    return "📊 {} منذ البداية: {} صفقة، {} رابحة ({:.0f}%)، الصافي {:+.1f}R ({:+.2f}$ بلوت 0.01)".format(
        NAMES[strat], len(rows), w, 100.0 * w / len(rows), sum(x["R"] for x in rows), sum(x["usd"] for x in rows))


def track_update(cfg, st, strat, c, quiet=False):
    keep = []
    for it in st.get("tracked", []):
        if it["strat"] != strat:
            keep.append(it)
            continue
        done = None
        sd = it["side"]
        for b in c:
            if b["t"] <= it["last_t"]:
                continue
            if not it["filled"]:
                if b["t"] > it["expire_t"]:
                    done = ("expired", 0.0, b["t"]); break
                if (b["l"] <= it["entry"]) if sd == 1 else (b["h"] >= it["entry"]):
                    it["filled"] = True
                    it["fill_t"] = b["t"]
                    if (b["l"] <= it["sl"]) if sd == 1 else (b["h"] >= it["sl"]):
                        done = ("loss", -1.0, b["t"]); break
            else:
                risk = abs(it["entry"] - it["sl"]) or 1
                fav = ((b["h"] - it["entry"]) if sd == 1 else (it["entry"] - b["l"])) / risk
                adv = ((it["entry"] - b["l"]) if sd == 1 else (b["h"] - it["entry"])) / risk
                it["mfe"] = max(it.get("mfe", 0.0), fav)
                it["mae"] = max(it.get("mae", 0.0), adv)
                if (b["l"] <= it["sl"]) if sd == 1 else (b["h"] >= it["sl"]):
                    done = ("loss", -1.0, b["t"]); break
                if (b["h"] >= it["tp"]) if sd == 1 else (b["l"] <= it["tp"]):
                    done = ("win", it["rr"], b["t"]); break
            it["last_t"] = b["t"]
        if not done:
            keep.append(it)
            continue
        result, r, t = done
        st["closed_keys"] = (st.get("closed_keys", []) + [trade_key(it)])[-500:]
        kind = "شراء" if sd == 1 else "بيع"
        ctx = dict(it.get("ctx", {}))
        if it.get("fill_t"):
            ctx["bars_to_fill"] = int((it["fill_t"] - it["bar_t"]) // it.get("gran", 300))
        ctx["mfe_R"] = round(it.get("mfe", 0.0), 2)
        ctx["mae_R"] = round(it.get("mae", 0.0), 2)
        log_result(strat, sd, it["entry"], it["sl"], it["tp"], result, r, r * it["usd"], t, ctx)
        if result == "expired":
            msg = "📌 الاستراتيجية: " + NAMES[strat] + "\n" + "⌛ إشارة {} ({} معلّق عند {:.2f}) انتهت دون تنفيذ. ألغِ الأمر المعلّق إن كان ما زال موجوداً.".format(
                NAMES[strat], kind, it["entry"])
        elif result == "win":
            msg = "📌 الاستراتيجية: " + NAMES[strat] + "\n" + "✅ صفقة {} ({} من {:.2f}) وصلت الهدف {:.2f}: {:+.1f}R ≈ {:+.2f}$ بلوت 0.01".format(
                NAMES[strat], kind, it["entry"], it["tp"], r, r * it["usd"])
        else:
            msg = "📌 الاستراتيجية: " + NAMES[strat] + "\n" + "❌ صفقة {} ({} من {:.2f}) ضربت الوقف {:.2f}: −1R ≈ −{:.2f}$ بلوت 0.01".format(
                NAMES[strat], kind, it["entry"], it["sl"], it["usd"])
        line = tally_line(strat)
        if line and result != "expired":
            msg += "\n" + line
        print(msg)
        if result == "expired":
            chan = "⌛ {}: الأمر المعلّق ({} عند {:.2f}) انتهى دون تنفيذ. ألغوه إن كان ما زال موجوداً.".format(NAMES[strat], kind, it["entry"])
        else:
            chan = short_result(NAMES[strat], sd, it["entry"], r * it["usd"])
        if not quiet:
            send_telegram(cfg, msg, chan)
    st["tracked"] = keep


def maybe_weekly_report(cfg, st):
    now = local(time.time())
    if now.weekday() != 6 or now.hour < 20:
        return
    tag = now.strftime("%Y-%m-%d")
    if st.get("last_report") == tag:
        return
    st["last_report"] = tag
    rows = [x for x in read_results() if x["result"] != "expired"]
    week_start = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
    lines = ["📅 التقرير الأسبوعي للبوت", ""]
    used = {x["strat"] for x in read_results()}
    for strat in [k for k in NAMES if k in used or k in ("btc_donch",)]:
        for label, rr in (("هذا الأسبوع", [x for x in rows if x["strat"] == strat and x["time"] >= week_start]),
                          ("منذ البداية", [x for x in rows if x["strat"] == strat])):
            if not rr:
                lines.append("{} | {}: لا صفقات".format(NAMES[strat], label))
                continue
            w = sum(1 for x in rr if x["R"] > 0)
            lines.append("{} | {}: {} صفقة، ربح {} ({:.0f}%، المتوقع {}%)، الصافي {:+.1f}R = {:+.2f}$ بلوت 0.01".format(
                NAMES[strat], label, len(rr), w, 100.0 * w / len(rr), EXPECTED_WIN[strat],
                sum(x["R"] for x in rr), sum(x["usd"] for x in rr)))
        lines.append("")
    lines.append("الحكم على أي استراتيجية يكون بعد 50 صفقة على الأقل. لا تغيّر القواعد بعد خسارة.")
    send_telegram(cfg, "\n".join(lines))


# ------------------------------------------------------------- الفحص
def check_fvg(cfg, st):
    alerts = cfg["ENABLE_FVG"]                         # off: no new BTC FVG alerts, open ones still tracked silently
    source, candles = get_candles(M15)
    c = closed_only(candles, M15)
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    sent = 0
    # check the last 2 closed bars, in case a scheduled run was late or skipped
    for i in (len(c) - 2, len(c) - 1):
        s = find_signal(c, i, ev, cfg)
        if not s or s["bar_t"] <= st.get("last_signal_bar", 0):
            continue
        if not alerts:
            st["last_signal_bar"] = s["bar_t"]
            continue
        if cfg["BTC_FVG_SL_USD"] > 0:                  # fixed scalping stop / target (Ismail: lose 5$ or win 10$ at 0.01 lot)
            sg = 1 if s["side"] == "BUY" else -1
            s["sl"] = s["entry"] - sg * cfg["BTC_FVG_SL_USD"]
            s["tp"] = s["entry"] + sg * cfg["BTC_FVG_TP_USD"]
            s["risk"] = cfg["BTC_FVG_SL_USD"]
            if any(it.get("strat") == "btc_fvg" for it in st.get("tracked", [])):
                print("BTC FVG signal skipped: one BTC FVG trade/order at a time")
                st["last_signal_bar"] = s["bar_t"]
                continue
        if time.time() - (s["bar_t"] + M15) > cfg["WAIT_HOURS"] * 3600:
            continue
        if cfg["SKIP_WEEKENDS"] and local(s["bar_t"] + M15).weekday() >= 5:
            print("weekend signal skipped", local(s["bar_t"]))
            st["last_signal_bar"] = s["bar_t"]
            continue
        msg = build_message(s, cfg, source)
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        if send_telegram(cfg, msg):
            sent += 1
        st["last_signal_bar"] = s["bar_t"]
        add_track(st, "btc_fvg", s, M15, int(cfg["WAIT_HOURS"] * 3600 // M15), abs(s["tp"] - s["entry"]) / s["risk"], s["risk"] * 0.01,
                  fvg_context(c, i, s["side"], ev))
    track_update(cfg, st, "btc_fvg", c, quiet=not alerts)
    last = c[-1]
    print("FVG checked {} | last closed bar {} | close {} | EMA {}".format(
        source, local(last["t"]).strftime("%Y-%m-%d %H:%M"), fmt(last["c"]), fmt(ev[-1])))
    return sent


def donchian_process(c, ev, av, cfg, st, start_t, notify):
    """Process closed 1h bars with t > start_t in order: manage an open position,
    otherwise look for a new breakout. notify(kind, payload) sends messages."""
    pos = st.get("donch_pos")
    for i in range(len(c)):
        if c[i]["t"] <= start_t:
            continue
        if pos:
            if c[i]["t"] > pos["bar_t"]:
                event, price = donchian_step(c, i, pos, cfg)
                if event:
                    notify("close", (pos, event, price, c[i]["t"]))
                    pos = None
                    continue      # like the backtest: a new entry is looked for from the next bar
        if not pos:
            side = donchian_entry(c, i, ev, av, cfg)
            if side != 0:
                entry = c[i]["c"]   # executed at next open ≈ this close
                risk = cfg["DONCH_ATR_MULT"] * av[i]
                pos = {"side": side, "entry": entry, "sl": entry - side * risk, "risk": risk, "bar_t": c[i]["t"]}
                win = c[i + 1 - cfg["DONCH_EXIT_N"]:i + 1]      # level checked at the next bar's close
                lvl = min(x["l"] for x in win) if side == 1 else max(x["h"] for x in win)
                notify("open", (pos, lvl))
        st["donch_last_t"] = c[i]["t"]
    st["donch_pos"] = pos
    return pos


def check_donchian(cfg, st):
    source, candles = get_candles(H1)
    c = closed_only(candles, H1)
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    av = atr_wilder(c, 14)
    if "donch_last_t" not in st:
        # first run: start watching from now, do not replay history
        st["donch_last_t"] = c[-1]["t"]
        st["donch_pos"] = None
        print("Donchian initialised at", local(c[-1]["t"]))
        return
    start_t = max(st["donch_last_t"], c[-1]["t"] - 24 * H1)

    def notify(kind, payload):
        if kind == "open":
            pos, lvl = payload
            msg = build_donch_entry(pos, lvl, cfg, source)
        else:
            pos, event, price, t = payload
            r = pos["side"] * (price - pos["entry"]) / pos["risk"]
            log_result("btc_donch", pos["side"], pos["entry"], pos["sl"], None,
                       "win" if r > 0 else "loss", r, r * pos["risk"] * 0.01, t)
            msg = build_donch_close(pos, event, price) + "\n" + tally_line("btc_donch")
            print(msg)
            send_telegram(cfg, msg, ("🔔 بيتكوين Donchian: أغلقوا الصفقة الآن.\n" if event != "sl" else "")
                          + short_result("بيتكوين Donchian", pos["side"], pos["entry"], r * pos["risk"] * 0.01, "{:,.0f}"))
            return
        nb = news_block(st)
        if nb:
            msg += "\n\n" + NEWS_LINE.format(nb)
        print(msg)
        send_telegram(cfg, msg)

    pos = donchian_process(c, ev, av, cfg, st, start_t, notify)
    print("Donchian checked {} | last 1h bar {} | close {} | position {}".format(
        source, local(c[-1]["t"]).strftime("%Y-%m-%d %H:%M"), fmt(c[-1]["c"]),
        "none" if not pos else ("BUY" if pos["side"] == 1 else "SELL") + " from " + fmt(pos["entry"])))


def check_once(cfg, st):
    if cfg["ENABLE_FVG"] or any(it.get("strat") == "btc_fvg" for it in st.get("tracked", [])):
        try:
            check_fvg(cfg, st)
        except Exception as e:  # noqa: BLE001
            print("FVG error:", e)
    if cfg["ENABLE_DONCHIAN"]:
        try:
            check_donchian(cfg, st)
        except Exception as e:  # noqa: BLE001
            print("Donchian error:", e)
    if cfg["ENABLE_BTC_SMC"] or cfg["ENABLE_BTC_BRK"] or any(
            it.get("strat") in ("btc_smc", "btc_brk") for it in st.get("tracked", [])):
        try:
            check_btc_m5(cfg, st)
        except Exception as e:  # noqa: BLE001
            print("BTC M5 error:", e)
    if cfg["ENABLE_GOLD"]:
        try:
            check_gold(cfg, st)
        except Exception as e:  # noqa: BLE001
            print("Gold error:", e)
    try:
        check_markets(cfg, st)
    except Exception as e:  # noqa: BLE001
        print("markets error:", e)
    try:
        maybe_news(cfg, st)
    except Exception as e:  # noqa: BLE001
        print("news error:", e)
    try:
        maybe_weekly_report(cfg, st)
    except Exception as e:  # noqa: BLE001
        print("report error:", e)


def trade_key(it):
    return "{}|{}|{}".format(it.get("strat"), it.get("bar_t"), it.get("side"))


def merge_state(mine, theirs):
    """Merge the state on GitHub (theirs) into this run's state (mine), in place. This run's state wins,
    but no open trade is lost: tracked trades known only on GitHub are kept, unless this run already closed them."""
    closed = list(mine.get("closed_keys", []))
    for k in theirs.get("closed_keys", []):
        if k not in closed:
            closed.append(k)
    closed_set = set(closed)
    tracked = [it for it in mine.get("tracked", []) if trade_key(it) not in set(theirs.get("closed_keys", []))]
    have = {trade_key(it) for it in tracked}
    for it in theirs.get("tracked", []):
        k = trade_key(it)
        if k not in have and k not in closed_set:
            tracked.append(it)
            have.add(k)
    mine["tracked"] = tracked
    mine["closed_keys"] = closed[-500:]
    # "last processed bar" markers: never go back in time
    for k in ("last_signal_bar", "last_gold_bar", "last_brk_bar", "last_smc_bar", "last_bsmc_bar", "last_bbrk_bar"):
        if theirs.get(k, 0) > mine.get(k, 0):
            mine[k] = theirs[k]
    # Donchian positions: keep the side that processed the most recent bar
    if theirs.get("donch_last_t", 0) > mine.get("donch_last_t", 0):
        mine["donch_last_t"], mine["donch_pos"] = theirs["donch_last_t"], theirs.get("donch_pos")
    for key, ms in theirs.get("mk", {}).items():
        mm = mine.setdefault("mk", {}).setdefault(key, {})
        if ms.get("donch_last_t", 0) > mm.get("donch_last_t", 0):
            mine["mk"][key] = ms
    return mine


def merge_results(mine_lines, theirs_lines):
    """results.csv: GitHub's rows win (manual corrections), this run's new trades are added."""
    def key(line):
        p = line.split(",")
        return tuple(p[1:5]) if len(p) > 5 else (line,)
    seen = {key(x) for x in theirs_lines}
    out = list(theirs_lines)
    for x in mine_lines:
        if key(x) not in seen:
            out.append(x)
            seen.add(key(x))
    return out


def _git(*args, check=True):
    return subprocess.run(["git"] + list(args), cwd=HERE, check=check, capture_output=True, text=True, timeout=60)


def push_state(cfg, st=None):
    """On GitHub Actions: save state.json and results.csv to the repo so the next run continues from them.
    No rebase: fetch the latest main, merge the files ourselves (this run wins, open trades are never dropped), push.
    Retries if someone pushed in between."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    spath = os.path.relpath(cfg["STATE_FILE"], HERE)
    rpath = os.path.relpath(RESULTS_FILE, HERE)
    try:
        if st is None:
            st = load_state(cfg)
        mine_res = open(RESULTS_FILE, encoding="utf-8").read().splitlines() if os.path.exists(RESULTS_FILE) else []
        _git("config", "user.name", "signal-bot")
        _git("config", "user.email", "signal-bot@users.noreply.github.com")
        _git("rebase", "--abort", check=False)          # leftovers of an old failed rebase
        for attempt in range(4):
            _git("fetch", "-q", "origin", "main")
            try:
                theirs = json.loads(_git("show", "origin/main:" + spath).stdout)
            except Exception:  # noqa: BLE001
                theirs = {}
            r = _git("show", "origin/main:" + rpath, check=False)
            theirs_res = r.stdout.splitlines() if r.returncode == 0 else []
            merge_state(st, theirs)
            res = merge_results(mine_res, theirs_res)
            _git("reset", "-q", "--hard", "origin/main")   # latest repo; our merged files go on top
            save_state(cfg, st)
            if res:
                with open(RESULTS_FILE, "w", encoding="utf-8") as f:
                    f.write("\n".join(res) + "\n")
            _git("add", spath, *([rpath] if res else []))
            if not _git("status", "--porcelain", spath, rpath).stdout.strip():
                return
            _git("commit", "-q", "-m", "update state")
            if _git("push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
                return
            time.sleep(5 + 5 * attempt)
        print("state push failed: 4 attempts")
    except Exception as e:  # noqa: BLE001
        print("state push failed:", e, getattr(e, "stderr", ""))


def run_loop(cfg, st, minutes):
    """Check every 5 minutes (30 s after each 5-minute close) until the time is up."""
    deadline = time.time() + minutes * 60
    while True:
        before = json.dumps(st, sort_keys=True, default=str)
        check_once(cfg, st)
        save_state(cfg, st)
        if json.dumps(st, sort_keys=True, default=str) != before:
            push_state(cfg, st)
        now = time.time()
        nxt = (int(now // M5) + 1) * M5 + 30
        if nxt > deadline:
            break
        time.sleep(max(10, nxt - now))
        sys.stdout.flush()


def main():
    cfg = load_config()
    if "--test" in sys.argv:
        ok = send_telegram(cfg, "✅ بوت الإشارات يعمل: بيتكوين + ذهب + إيثيريوم{}".format(
            "" if cfg["TWELVEDATA_API_KEY"] else " ⚠️ مفتاح Twelve Data غير موجود بعد"))
        print("sent" if ok else "not sent")
        return
    if "--push-state" in sys.argv:          # used by the workflow's last step
        push_state(cfg)
        return
    st = load_state(cfg)
    if "--once" in sys.argv:
        check_once(cfg, st)
        save_state(cfg, st)
        return
    if "--loop-minutes" in sys.argv:
        run_loop(cfg, st, float(sys.argv[sys.argv.index("--loop-minutes") + 1]))
        return
    send_telegram(cfg, "✅ بوت الإشارات بدأ العمل على هذا الجهاز")
    run_loop(cfg, st, 10 ** 9)


if __name__ == "__main__":
    main()
