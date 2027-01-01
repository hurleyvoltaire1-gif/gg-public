"""Watch several tennis matches at once and post to Discord only. Alerts only."""
import os, time
from datetime import datetime
from upsets import api, post, sets_text, details, report_lines, FAVORITE

SWING = 0.10   # post when a price moves this much
EVERY = 45     # seconds between rounds

def find(names):
    series = [s["ticker"] for s in api("/series", category="Sports", tags="Tennis")["series"]
              if s["ticker"].endswith(("MATCH", "DOUBLES")) and "EXACT" not in s["ticker"]]
    found = {}
    for s in series:
        try:
            for m in api("/markets", series_ticker=s, status="open", limit=1000)["markets"]:
                title = (m.get("yes_sub_title") or "").lower()
                for n in names:
                    n2 = n.lower()
                    if title == n2 or ("/" in title and "/" in n2 and
                                       all(p.strip() in title for p in n2.split("/"))):
                        found[n] = m
        except Exception as e:
            print(s, "skipped:", type(e).__name__, getattr(e, "code", ""))
        time.sleep(0.2)
    return found

def price_of(m):
    bid, ask = float(m.get("yes_bid_dollars") or 0), float(m.get("yes_ask_dollars") or 0)
    return (bid + ask) / 2, ask

def pre_match(ticker, start_date):
    start = int(datetime.fromisoformat(start_date.replace("Z", "+00:00")).timestamp())
    t = api("/markets/trades", ticker=ticker, max_ts=start, limit=1)["trades"]
    return float(t[0]["yes_price_dollars"]) if t else None

def first_set_upset(m, ms, live):
    """Message if a clear pre-match favorite on either side lost set 1."""
    first = live.get("competitor1_round_scores") or []
    if not first or first[0].get("outcome") not in ("winner", "loser"):
        return None
    mine = m["custom_strike"]["tennis_competitor"] == live.get("competitor1_id")
    i_won = (first[0]["outcome"] == "winner") == mine
    before = pre_match(m["ticker"], ms["start_date"])
    if before is None:
        return None
    if before >= FAVORITE and not i_won:
        who, level = m["yes_sub_title"], before
    elif before <= 1 - FAVORITE and i_won:
        who, level = "The favorite against " + m["yes_sub_title"], 1 - before
    else:
        return None
    return who, [f"{ms.get('title')}: priced about {level*100:.0f}c before the match",
                 f"Set scores (first player in the title first): {sets_text(live)}"] + report_lines(m["yes_sub_title"])

def step(m, st):
    """Check one match and post anything new. Returns False once it is over."""
    name = m["yes_sub_title"]
    if m.get("status") not in ("active", "open"):
        result = {"yes": "won", "no": "lost"}.get(m.get("result"), "result pending")
        post(f"{name}: match over", [f"{name} {result}"] + report_lines(name))
        return False
    mid, ask = price_of(m)
    try:
        ms, live = details(m["event_ticker"])
    except Exception:
        ms, live = {}, {}
    title = ms.get("title") or name
    sets, done = sets_text(live), live.get("completed_rounds") or 0
    lines = [f"{name}: {ask*100:.0f}c ask", f"Sets: {sets or 'none finished yet'}"] + report_lines(name)
    if "price" not in st:
        st["price"], st["done"] = mid, done
    elif done > st["done"]:
        st["done"] = done
        post(f"{title}: set {done} finished", lines)
    elif ask > 0 and abs(mid - st["price"]) >= SWING:
        word = "up" if mid > st["price"] else "down"
        post(f"{title}: {name} {word} from {st['price']*100:.0f}c", lines)
        st["price"] = mid
    if not st.get("upset") and ms and done:
        hit = first_set_upset(m, ms, live)
        if hit:
            post(f"{hit[0]} lost the first set", hit[1])
        st["upset"] = True
    return True

def main():
    names = [n.strip() for n in os.environ["PLAYERS"].split(";") if n.strip()]
    found = find(names)
    missing = [n for n in names if n not in found]
    lines = [f"{n}: {float(m.get('yes_ask_dollars') or 0)*100:.0f}c" for n, m in found.items()]
    if missing:
        lines += ["", "Not found on Kalshi: " + ", ".join(missing)]
    post(f"Now watching {len(found)} matches", lines or ["Nothing found."])
    print("watching", len(found), "missing", missing)
    state = {m["ticker"]: {} for m in found.values()}
    end = time.time() + float(os.environ.get("HOURS") or 5.5) * 3600
    while state and time.time() < end:
        try:
            for m in api("/markets", tickers=",".join(state))["markets"]:
                if not step(m, state[m["ticker"]]):
                    del state[m["ticker"]]
        except Exception as e:
            print("round failed:", type(e).__name__, getattr(e, "code", ""))
        time.sleep(EVERY)

if __name__ == "__main__":
    main()
