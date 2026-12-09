"""Download hourly history from Twelve Data (free key) into data/<SYMBOL>.csv.
Runs on GitHub Actions with the TWELVEDATA_API_KEY secret. Used only for strategy research."""
import csv, json, os, time, urllib.parse, urllib.request

KEY = os.environ["TWELVEDATA_API_KEY"]
SYMBOLS = os.environ.get("SYMBOLS", "XAU/USD,XAG/USD,EUR/USD,GBP/USD,USD/JPY,AUD/USD,GBP/JPY,ETH/USD,WTI/USD").split(",")
START = os.environ.get("START", "2022-01-01")
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(OUT, exist_ok=True)


def get(params):
    q = urllib.parse.urlencode(dict(params, apikey=KEY))
    with urllib.request.urlopen("https://api.twelvedata.com/time_series?" + q, timeout=60) as r:
        return json.loads(r.read().decode())


for sym in SYMBOLS:
    rows, end = {}, None
    for page in range(12):
        p = {"symbol": sym, "interval": "1h", "outputsize": 5000, "timezone": "UTC", "order": "DESC"}
        if end:
            p["end_date"] = end
        d = get(p)
        time.sleep(9)                       # free plan: max 8 requests per minute
        if d.get("status") != "ok":
            print(sym, "stop:", str(d.get("message", d))[:150])
            break
        vals = d.get("values", [])
        new = 0
        for v in vals:
            if v["datetime"] not in rows:
                rows[v["datetime"]] = v; new += 1
        oldest = vals[-1]["datetime"] if vals else None
        print(sym, "page", page, "bars", len(vals), "new", new, "oldest", oldest)
        if not vals or new == 0 or oldest <= START:
            break
        end = oldest
    if rows:
        fn = os.path.join(OUT, sym.replace("/", "") + ".csv")
        with open(fn, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["datetime", "open", "high", "low", "close"])
            for k in sorted(rows):
                v = rows[k]; w.writerow([k, v["open"], v["high"], v["low"], v["close"]])
        print("saved", fn, len(rows))
