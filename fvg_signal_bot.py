"""
بوت إشارات FVG + الترند للبيتكوين على تيليغرام - نسخة إسماعيل
FVG + EMA200 trend signal bot for BTC -> Telegram.

نفس قاعدة الروبوت Ismail_FVG_Trend_EA والاختبار التاريخي:
  - فريم 15 دقيقة، آخر 3 شموع مغلقة
  - FVG صاعد: قاع الشمعة 3 > قمة الشمعة 1  (والسعر فوق EMA200)
  - FVG هابط: قمة الشمعة 3 < قاع الشمعة 1  (والسعر تحت EMA200)
  - الدخول: أمر معلّق عند حافة الفجوة
  - الوقف: خلف الشمعة 1 | الهدف: ضعف المخاطرة
  - صلاحية الإشارة: 4 ساعات

لا يحتاج أي مكتبة إضافية (Python 3.8 أو أحدث فقط).

التشغيل:
  python fvg_signal_bot.py          -> يعمل باستمرار (على حاسوب)
  python fvg_signal_bot.py --once   -> فحص واحد ثم يخرج (للتشغيل المجاني على GitHub)
  python fvg_signal_bot.py --test   -> يرسل رسالة تجربة إلى تيليغرام
"""

import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------------- الإعدادات
# تُقرأ من متغيرات البيئة أو من ملف config.json بجانب السكربت
HERE = os.path.dirname(os.path.abspath(__file__))


def load_config():
    cfg = {}
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)

    def get(key, default):
        return os.environ.get(key, cfg.get(key, default))

    return {
        "TELEGRAM_TOKEN": str(get("TELEGRAM_TOKEN", "")).strip(),
        "TELEGRAM_CHAT_ID": str(get("TELEGRAM_CHAT_ID", "")).strip(),
        "BALANCE": float(get("BALANCE", 18)),            # رصيدك بالدولار
        "RISK_PCT": float(get("RISK_PCT", 1.0)),         # المخاطرة لكل صفقة %
        "RR": float(get("RR", 2.0)),                     # العائد إلى المخاطرة
        "EMA_PERIOD": int(get("EMA_PERIOD", 200)),
        "MIN_GAP_PCT": float(get("MIN_GAP_PCT", 0.05)),  # أصغر فجوة % من السعر
        "WAIT_HOURS": float(get("WAIT_HOURS", 4)),       # صلاحية الإشارة
        "SKIP_WEEKENDS": str(get("SKIP_WEEKENDS", "true")).lower() == "true",
        "MIN_LOT": float(get("MIN_LOT", 0.01)),          # أصغر لوت عند Exness
        "LOT_STEP": float(get("LOT_STEP", 0.01)),
        "STATE_FILE": str(get("STATE_FILE", os.path.join(HERE, "state.json"))),
    }


TF_SEC = 15 * 60
ALGIERS = timezone(timedelta(hours=1))
UA = {"User-Agent": "fvg-signal-bot/1.0"}


# ------------------------------------------------------------- البيانات
def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def candles_coinbase(n_pages=2):
    """Coinbase BTC-USD 15m candles, oldest -> newest. Each page = 300 bars."""
    out = {}
    end = int(time.time())
    for _ in range(n_pages):
        start = end - 300 * TF_SEC
        q = urllib.parse.urlencode({
            "granularity": TF_SEC,
            "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
        })
        rows = http_json("https://api.exchange.coinbase.com/products/BTC-USD/candles?" + q)
        for t, low, high, op, cl, vol in rows:
            out[int(t)] = {"t": int(t), "o": float(op), "h": float(high), "l": float(low), "c": float(cl)}
        end = start
    return [out[k] for k in sorted(out)]


def candles_binance():
    """Binance BTCUSDT 15m candles (fallback)."""
    rows = http_json("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=1000")
    return [{"t": int(k[0]) // 1000, "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])}
            for k in rows]


def get_candles():
    for name, fn in (("Coinbase", candles_coinbase), ("Binance", candles_binance)):
        try:
            c = fn()
            if len(c) > 250:
                return name, c
        except Exception as e:  # noqa: BLE001
            print("data error from", name, ":", e)
    raise RuntimeError("no market data available")


def closed_only(candles, now=None):
    now = now or time.time()
    return [c for c in candles if c["t"] + TF_SEC <= now]


# ------------------------------------------------------------- القاعدة
def ema(values, period):
    """Same as pandas ewm(span=period, adjust=True)."""
    alpha = 2.0 / (period + 1.0)
    out, num, den = [], 0.0, 0.0
    for v in values:
        num = v + (1 - alpha) * num
        den = 1 + (1 - alpha) * den
        out.append(num / den)
    return out


def find_signal(c, i, ema_vals, cfg):
    """Check the FVG formed by bars i-2, i-1, i (bar i just closed).
    Returns a signal dict or None."""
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


def lot_size(risk_price, cfg):
    """Exness BTCUSDm: 1.00 lot = 1 BTC, so loss = lot * price distance."""
    risk_money = cfg["BALANCE"] * cfg["RISK_PCT"] / 100.0
    step = cfg["LOT_STEP"]
    lots = math.floor((risk_money / risk_price) / step) * step
    min_risk = cfg["MIN_LOT"] * risk_price
    return round(lots, 2), risk_money, min_risk


# ------------------------------------------------------------- تيليغرام
def send_telegram(cfg, text):
    if not cfg["TELEGRAM_TOKEN"] or not cfg["TELEGRAM_CHAT_ID"]:
        print("[telegram not configured]\n" + text)
        return False
    data = urllib.parse.urlencode({"chat_id": cfg["TELEGRAM_CHAT_ID"], "text": text}).encode()
    url = "https://api.telegram.org/bot{}/sendMessage".format(cfg["TELEGRAM_TOKEN"])
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
            return r.status == 200
    except Exception as e:  # noqa: BLE001
        print("telegram error:", e)
        return False


def fmt(p):
    return "{:,.0f}".format(p)


def local(ts):
    return datetime.fromtimestamp(ts, ALGIERS)


def build_message(s, cfg, source):
    bar_close = local(s["bar_t"] + TF_SEC)
    expires = bar_close + timedelta(hours=cfg["WAIT_HOURS"])
    lots, risk_money, min_risk = lot_size(s["risk"], cfg)
    head = "🟢 إشارة شراء (Buy Limit)" if s["side"] == "BUY" else "🔴 إشارة بيع (Sell Limit)"
    lines = [
        head + " | BTCUSD | M15",
        "",
        "📍 الدخول: " + fmt(s["entry"]),
        "🛑 الوقف: " + fmt(s["sl"]) + "  (المسافة " + fmt(s["risk"]) + "$)",
        "🎯 الهدف: " + fmt(s["tp"]) + "  (1:" + "{:g}".format(cfg["RR"]) + ")",
        "⏳ صالحة حتى: " + expires.strftime("%H:%M") + " بتوقيت الجزائر، ثم ألغِ الأمر",
        "",
        "FVG: " + fmt(s["gap"][0]) + " - " + fmt(s["gap"][1]) + " | EMA200: " + fmt(s["ema"]),
        "",
    ]
    if lots >= cfg["MIN_LOT"]:
        lines.append("💰 اللوت المناسب لرصيد {}$ ومخاطرة {:g}%: {:.2f}".format(
            fmt(cfg["BALANCE"]), cfg["RISK_PCT"], lots))
        lines.append("   الخسارة إن ضُرب الوقف ≈ {:.2f}$".format(lots * s["risk"]))
    else:
        pct = 100.0 * min_risk / cfg["BALANCE"] if cfg["BALANCE"] > 0 else 0
        lines.append("⚠️ قاعدة {:g}% = {:.2f}$ فقط، وأصغر لوت 0.01 يخاطر بـ {:.2f}$ ({:.0f}% من رصيدك).".format(
            cfg["RISK_PCT"], risk_money, min_risk, pct))
        lines.append("   حسب قواعدك: لا تدخل هذه الصفقة بالحساب الحقيقي. سجّلها كتدريب أو نفّذها على الديمو.")
    wd = bar_close.weekday()
    if wd >= 5:
        lines.append("⚠️ ويكند: السيولة ضعيفة والإشارات أقل موثوقية.")
    lines += [
        "",
        "تحقق من أخبار أمريكا القوية (CPI / FOMC / NFP) خلال 30 دقيقة قبل الدخول.",
        "السعر من " + source + " وقد يختلف قليلاً عن Exness.",
        "إشارة فنية فقط، القرار لك. ضع الوقف مع الدخول دائماً.",
    ]
    return "\n".join(lines)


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


# ------------------------------------------------------------- الفحص
def check_once(cfg, st):
    source, candles = get_candles()
    c = closed_only(candles)
    ev = ema([x["c"] for x in c], cfg["EMA_PERIOD"])
    sent = 0
    # check the last 2 closed bars, in case a scheduled run was late or skipped
    for i in (len(c) - 2, len(c) - 1):
        s = find_signal(c, i, ev, cfg)
        if not s or s["bar_t"] <= st.get("last_signal_bar", 0):
            continue
        if time.time() - (s["bar_t"] + TF_SEC) > cfg["WAIT_HOURS"] * 3600:
            continue
        if cfg["SKIP_WEEKENDS"] and local(s["bar_t"] + TF_SEC).weekday() >= 5:
            print("weekend signal skipped", local(s["bar_t"]))
            st["last_signal_bar"] = s["bar_t"]
            continue
        msg = build_message(s, cfg, source)
        print(msg)
        if send_telegram(cfg, msg):
            sent += 1
        st["last_signal_bar"] = s["bar_t"]
    last = c[-1]
    print("checked {} | last closed bar {} | close {} | EMA {}".format(
        source, local(last["t"]).strftime("%Y-%m-%d %H:%M"), fmt(last["c"]), fmt(ev[-1])))
    return sent


def main():
    cfg = load_config()
    if "--test" in sys.argv:
        ok = send_telegram(cfg, "✅ بوت إشارات FVG يعمل. رصيد الحساب في الإعدادات: {}$".format(fmt(cfg["BALANCE"])))
        print("sent" if ok else "not sent")
        return
    st = load_state(cfg)
    if "--once" in sys.argv:
        check_once(cfg, st)
        save_state(cfg, st)
        return
    send_telegram(cfg, "✅ بوت إشارات FVG بدأ العمل (BTC | M15)")
    while True:
        try:
            check_once(cfg, st)
            save_state(cfg, st)
        except Exception as e:  # noqa: BLE001
            print("error:", e)
        # wake up ~20 seconds after the next 15-minute close
        now = time.time()
        nxt = (int(now // TF_SEC) + 1) * TF_SEC + 20
        time.sleep(max(30, nxt - now))


if __name__ == "__main__":
    main()
