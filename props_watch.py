"""Post to Discord when a stat-sheet line is cheap enough on Kalshi. Alerts only."""
import json, re, time, unicodedata
from datetime import datetime, timezone
from odds_alert import get
from upsets import api, post

MARGIN = 3   # cents below my ceiling before it counts as good
DROP = 5     # alert again only after a further fall this big

def plain(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", "", s).split())

def ceiling(hits, games):
    """The sheet's hit rate marked down for small samples, in cents."""
    return round(100 * (hits + 2) / (games + 4))

def markets(stat, day):
    out, cursor = [], ""
    while True:
        q = {"series_ticker": f"KXNBA{stat}", "status": "open", "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        data = api("/markets", **q)
        out += [m for m in data.get("markets", []) if day in m["ticker"]]
        cursor = data.get("cursor")
        if not cursor:
            return out
        time.sleep(0.3)

def match(ms, name, line):
    words = plain(name).split()
    for m in ms:
        text = plain(m.get("yes_sub_title") or m.get("title"))
        if all(w in text.split() for w in words) and round(float(m.get("floor_strike") or 0) + 0.5) == line:
            return m
    return None

def injuries():
    try:
        data = get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries")[0]
        return {plain(i["athlete"]["displayName"]): i["status"]
                for team in data["injuries"] for i in team["injuries"]}
    except Exception as e:
        print("injury check failed:", type(e).__name__)
        return None

def main():
    sheet = json.load(open("props.json"))
    try:
        seen = json.load(open("props_seen.json"))
    except Exception:
        seen = {}
    if seen.get("_day") != sheet["day"]:
        seen = {"_day": sheet["day"]}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    legs = [l for l in sheet["legs"] if l[5] > now]
    if not legs:
        print("all games have started")
        return
    hurt = injuries()
    stats = {s: markets(s, sheet["day"]) for s in sorted({l[1] for l in legs})}
    table, missing = [], 0
    for name, stat, line, hits, games, tip, note in legs:
        label = f"{name} {line}+ {stat}"
        m = match(stats[stat], name, line)
        status = None if hurt is None else hurt.get(plain(name))
        ask = round(float((m or {}).get("yes_ask_dollars") or 0) * 100)
        if not m or not 0 < ask < 100:
            missing += 1
            continue
        top = ceiling(hits, games)
        table.append(f"{label}: {ask}c (good at {top - MARGIN}c or less)")
        if status and status.lower() in ("out", "doubtful"):
            continue
        if ask > top - MARGIN or ask > seen.get(label, 100) - DROP:
            continue
        injury = ("Injury check failed, look it up." if hurt is None else
                  f"ESPN injury status: {status}" if status else "Not on ESPN's injury list when checked.")
        post(f"Good price: {label} at {ask}c", [
            f"Kalshi ask {ask}c. My ceiling is {top}c, so it is {top - ask}c under.",
            f"Why: the sheet shows {hits}/{games} ({100 * hits / games:.0f}%). I mark that down to {top}% for small samples.",
            injury, f"What could go wrong: {sheet['notes'][note]}",
            "A big discount can also mean the market has news the sheet lacks. The sheet's record is not checked by me."])
        seen[label] = ask
        time.sleep(1)
    print(f"{len(table)} lines priced, {missing} not found on Kalshi")
    if "_summary" not in seen:
        rows = table + [f"{missing} lines not found on Kalshi yet."]
        for i in range(0, len(rows), 40):
            post("Watching your stat sheet", rows[i:i + 40])
            time.sleep(1)
        seen["_summary"] = 1 if table else None
        if not table:
            del seen["_summary"]
    json.dump(seen, open("props_seen.json", "w"))

if __name__ == "__main__":
    main()
