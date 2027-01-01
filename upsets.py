"""Alert when a clear tennis favorite loses the first set. Alerts only."""
import glob, json, os, re, time, urllib.parse, urllib.request
from datetime import datetime
from odds_alert import get

API = "https://api.elections.kalshi.com/trade-api/v2"
FAVORITE = 0.70      # pre-match price that counts as a clear favorite
LOOKBACK = 3 * 3600  # how far back to look for finished first sets

def api(path, **q):
    return get(f"{API}{path}?{urllib.parse.urlencode(q)}")[0]

def tours():
    """Every tennis tour on Kalshi that has a set-winner series, ITF included."""
    series = api("/series", category="Sports", tags="Tennis")["series"]
    return sorted(s["ticker"][:-len("SETWINNER")] for s in series
                  if s["ticker"].endswith("SETWINNER"))

def sets_text(d):
    one, two = d.get("competitor1_round_scores") or [], d.get("competitor2_round_scores") or []
    return ", ".join(f"{a.get('score')}-{b.get('score')}" for a, b in zip(one, two))

def details(match_event):
    ms = api("/milestones", related_event_ticker=match_event, limit=5)["milestones"][0]
    live = api(f"/live_data/milestone/{ms['id']}")["live_data"]["details"]
    return ms, live

def report_lines(name):
    """The written report on this player's match, from the last two days of reports/."""
    words = [p.split()[-1].lower() for p in name.split("/") if p.split()]
    oldest = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))
    for path in sorted(glob.glob("reports/*.md"), reverse=True):
        if os.path.basename(path)[:10] < oldest:
            continue
        with open(path, encoding="utf-8") as f:
            blocks = re.split(r"\n(?=## )|\n\n(?=\*\*)", f.read())
        for block in blocks:
            head = block.strip().split("\n")[0].lower()
            if words and " vs " in head and all(re.search(rf"\b{re.escape(x)}\b", head) for x in words):
                return ["", block.strip()]
    return ["", "No written report on this match yet."]

def check(m, tour):
    """Return card lines if this lost set-1 market belonged to a clear favorite."""
    _, code, _, side = m["ticker"].split("-")
    match_event = f"{tour}MATCH-{code}"
    ticker = f"{match_event}-{side}"
    ms, live = details(match_event)
    start = int(datetime.fromisoformat(ms["start_date"].replace("Z", "+00:00")).timestamp())
    trades = api("/markets/trades", ticker=ticker, max_ts=start, limit=1)["trades"]
    if not trades:
        return None
    before = float(trades[0]["yes_price_dollars"])
    if before < FAVORITE:
        return None
    name = m["yes_sub_title"]
    now = api(f"/markets/{ticker}")["market"]
    d = ms.get("details", {})
    score = sets_text(live) or "not available"
    lines = [f"{ms.get('title')}, {d.get('tournament_name', '')} {d.get('round', '')}",
             f"Price before the match: {before*100:.0f}c",
             f"Price now: {float(now.get('yes_ask_dollars') or 0)*100:.0f}c ask",
             f"Set scores (first player in the title listed first): {score}"]
    for i in (1, 2):
        stats = live.get(f"competitor{i}_statistics")
        if stats:
            lines.append(f"Player {i} stats: " + ", ".join(f"{k} {v}" for k, v in stats.items())[:300])
    return lines + report_lines(name)

def post(title, lines):
    body = {"username": "17", "embeds": [{"title": title, "color": 0xE67E22,
            "description": "\n".join(lines)[:4000]}]}
    req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "odds-alert/1.0"})
    urllib.request.urlopen(req, timeout=30).close()

def main():
    try:
        seen = json.load(open("seen.json"))
    except Exception:
        seen = []
    since = int(time.time()) - LOOKBACK
    for tour in tours():
        time.sleep(0.2)
        markets, cursor = [], ""
        try:
            while True:
                q = {"series_ticker": f"{tour}SETWINNER", "min_close_ts": since, "limit": 200}
                if cursor:
                    q["cursor"] = cursor
                data = api("/markets", **q)
                markets += data.get("markets", [])
                cursor = data.get("cursor")
                if not cursor:
                    break
        except Exception as e:
            print(tour, "failed:", type(e).__name__, getattr(e, "code", ""))
            continue
        lost = [m for m in markets if m.get("result") == "no"
                and m["event_ticker"].endswith("-1") and m["ticker"] not in seen]
        sent = 0
        for m in lost:
            try:
                lines = check(m, tour)
                if lines:
                    post(f"{m['yes_sub_title']} (favorite) lost the first set", lines)
                    sent += 1
                seen.append(m["ticker"])
                time.sleep(0.3)
            except Exception as e:
                print(m["ticker"], "skipped:", type(e).__name__, getattr(e, "code", ""))
        print(f"{tour}: {len(markets)} set markets, {len(lost)} new first-set losers, {sent} alerts")
    json.dump(seen[-2000:], open("seen.json", "w"))

if __name__ == "__main__":
    main()
