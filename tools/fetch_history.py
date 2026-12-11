"""Download hourly history from Twelve Data (free key) into data/<SYMBOL>.csv.
Runs on GitHub Actions with the TWELVEDATA_API_KEY secret. Used only for strategy research."""
import csv, gzip, json, os, time, urllib.error, urllib.parse, urllib.request

KEY = os.environ.get("TWELVEDATA_API_KEY", "")
SYMBOLS = os.environ.get("SYMBOLS", "XAU/USD,XAG/USD,EUR/USD,GBP/USD,USD/JPY,AUD/USD,GBP/JPY,ETH/USD,WTI/USD").split(",")
START = os.environ.get("START", "2022-01-01")
INTERVAL = os.environ.get("INTERVAL", "1h")
MAX_PAGES = int(os.environ.get("MAX_PAGES", "12"))
PAUSE = float(os.environ.get("PAUSE", "9"))
GZIP = os.environ.get("GZIP", "") == "1"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "_log.txt"), "w")


def log(*a):
    line = " ".join(str(x) for x in a)
    print(line); LOG.write(line + "\n"); LOG.flush()


log("key present:", bool(KEY), "length", len(KEY))


def get(params):
    q = urllib.parse.urlencode(dict(params, apikey=KEY))
    try:
        with urllib.request.urlopen("https://api.twelvedata.com/time_series?" + q, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"status": "error", "message": "HTTP %s %s" % (e.code, e.read()[:200])}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "message": repr(e)}


for sym in SYMBOLS:
    rows, end = {}, None
    for page in range(MAX_PAGES):
        p = {"symbol": sym, "interval": INTERVAL, "outputsize": 5000, "timezone": "UTC", "order": "DESC"}
        if end:
            p["end_date"] = end
        d = get(p)
        time.sleep(PAUSE)                   # free plan: max 8 requests per minute (the bot uses some too)
        if d.get("status") != "ok":
            log(sym, "stop:", str(d.get("message", d))[:150])
            break
        vals = d.get("values", [])
        new = 0
        for v in vals:
            if v["datetime"] not in rows:
                rows[v["datetime"]] = v; new += 1
        oldest = vals[-1]["datetime"] if vals else None
        log(sym, "page", page, "bars", len(vals), "new", new, "oldest", oldest)
        if not vals or new == 0 or oldest <= START:
            break
        end = oldest
    if rows:
        fn = os.path.join(OUT, sym.replace("/", "") + ("" if INTERVAL == "1h" else "_" + INTERVAL) + ".csv" + (".gz" if GZIP else ""))
        with (gzip.open(fn, "wt", newline="") if GZIP else open(fn, "w", newline="")) as f:
            w = csv.writer(f); w.writerow(["datetime", "open", "high", "low", "close"])
            for k in sorted(rows):
                v = rows[k]; w.writerow([k, v["open"], v["high"], v["low"], v["close"]])
        log("saved", fn, len(rows))
