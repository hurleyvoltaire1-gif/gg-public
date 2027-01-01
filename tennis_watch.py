"""Follow one tennis match and post updates to Discord. Alerts only, never bets.
Usage: python tennis_watch.py "Shelton" [your fair chance in %, e.g. 62]"""
import sys, time, urllib.parse
from odds_alert import get, post_discord, kalshi_markets, cost_with_fee
import json, os, urllib.request

API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ["KXATPMATCH", "KXWTAMATCH", "KXATPCHALLENGERMATCH", "KXWTACHALLENGERMATCH"]
SWING = 0.07          # post when the price moves this much
EVERY = 30            # seconds between checks
MIN_EDGE = 0.04       # tennis estimates are rough, so ask for a wider gap

def find_market(name):
    hits = []
    for s in SERIES:
        try:
            hits += [m for m in kalshi_markets(s)
                     if name.lower() in (m.get("yes_sub_title") or "").lower()]
        except Exception as e:
            print(s, "skipped:", type(e).__name__)
    if not hits:
        sys.exit("No open Kalshi match found for that name.")
    events = {m["event_ticker"] for m in hits}
    if len(events) > 1:
        sys.exit("Several matches found, use a fuller name: " + ", ".join(sorted(events)))
    return hits[0]

def card(title, lines, color):
    body = {"username": "17", "embeds": [{"title": title, "description": "\n".join(lines), "color": color}]}
    req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"],
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "odds-alert/1.0"})
    urllib.request.urlopen(req, timeout=30).close()

def score(event):
    """Best effort: Kalshi's live feed. Returns (status, text)."""
    try:
        q = urllib.parse.urlencode({"related_event_ticker": event, "limit": 5})
        ms = get(f"{API}/milestones?{q}")[0]["milestones"]
        d = get(f"{API}/live_data/milestone/{ms[0]['id']}")[0]["live_data"]["details"]
        one = d.get("competitor1_round_scores") or []
        two = d.get("competitor2_round_scores") or []
        done = ", ".join(f"{a.get('score')}-{b.get('score')}" for a, b in zip(one, two))
        games = f"{d.get('competitor1_current_round_score', 0)}-{d.get('competitor2_current_round_score', 0)}"
        text = [f"Finished sets: {done or 'none yet'}", f"Current set games: {games}"]
        if d.get("live_data_delayed"):
            text.append("(score feed is delayed)")
        return str(d.get("status", "")), "\n".join(text)[:1000]
    except Exception:
        return "", ""

def reason(price, last, status, last_status, edge, had_edge):
    if last is None:
        return "Watching"
    if abs(price - last) >= SWING:
        return "Price jumped" if price > last else "Price dropped"
    if edge is not None and edge >= MIN_EDGE and not had_edge:
        return "Below your number"
    if status != last_status:
        return f"Match status: {status}"
    return None

def main():
    name = sys.argv[1]
    fair = float(sys.argv[2]) / 100 if len(sys.argv) > 2 and sys.argv[2] else None
    m = find_market(name)
    player, ticker, event = m["yes_sub_title"], m["ticker"], m["event_ticker"]
    last, last_status, had_edge, errors = None, "", False, 0
    end = time.time() + 5 * 3600
    while time.time() < end:
        try:
            m = get(f"{API}/markets/{ticker}")[0]["market"]
            if m.get("status") not in ("active", "open"):
                card(f"{player}: market closed", [f"Result: {m.get('result') or 'pending'}"], 0x95A5A6)
                return
            ask = float(m.get("yes_ask_dollars") or 0)
            bid = float(m.get("yes_bid_dollars") or 0)
            if 0 < ask < 1:
                status, text = score(event)
                price = (ask + bid) / 2
                edge = None if fair is None else fair - cost_with_fee(ask)
                why = reason(price, last, status, last_status, edge, had_edge)
                if why:
                    lines = [f"Kalshi bid {bid*100:.0f}c / ask {ask*100:.0f}c"]
                    if last is not None:
                        lines.append(f"Was {last*100:.0f}c at the last update")
                    if fair is not None:
                        lines.append(f"Your number {fair*100:.0f}% (set before the match), "
                                     f"gap after fee {edge*100:+.1f}c")
                    lines.append(text)
                    good = edge is not None and edge >= MIN_EDGE
                    card(f"{player}: {why}", lines, 0x2ECC71 if good else 0x3498DB)
                    last, last_status = price, status
                had_edge = edge is not None and edge >= MIN_EDGE
            errors = 0
        except Exception as e:
            errors += 1
            print("check failed:", type(e).__name__, getattr(e, "code", ""))
            if errors >= 10:
                card(f"{player}: watcher stopped", ["Too many errors."], 0xE74C3C)
                sys.exit(1)
        time.sleep(EVERY)

if __name__ == "__main__":
    main()
