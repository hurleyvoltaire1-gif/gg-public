"""Compare Kalshi game prices with sportsbook odds and post good ones to Discord.
Alerts only. It never places a bet."""
import json, math, os, sys, urllib.parse, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SPORTS = {"NFL": ("KXNFLGAME", "americanfootball_nfl"),
          "NBA": ("KXNBAGAME", "basketball_nba")}
MIN_EDGE = 0.02      # alert when fair chance beats cost by 2 cents or more
MIN_BOOKS = 3        # need at least this many sportsbooks to trust the average
MAX_ALERTS = 5       # per run, best first
ET = ZoneInfo("America/New_York")

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "odds-alert/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r), r.headers

def post_discord(text):
    req = urllib.request.Request(
        os.environ["DISCORD_WEBHOOK_URL"],
        data=json.dumps({"username": "17", "content": text[:2000]}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "odds-alert/1.0"})
    urllib.request.urlopen(req, timeout=30).close()

def kalshi_markets(series):
    markets, cursor = [], ""
    while True:
        q = {"series_ticker": series, "status": "open", "limit": 200}
        if cursor:
            q["cursor"] = cursor
        data, _ = get("https://api.elections.kalshi.com/trade-api/v2/markets?"
                      + urllib.parse.urlencode(q))
        markets += data.get("markets", [])
        cursor = data.get("cursor")
        if not cursor:
            return markets

def fair_chances(game):
    """Average chance for each team, with each sportsbook's cut removed."""
    totals, n = {}, 0
    for book in game.get("bookmakers", []):
        for m in book.get("markets", []):
            o = m.get("outcomes", [])
            if m.get("key") != "h2h" or len(o) != 2:
                continue
            raw = {x["name"]: 1 / x["price"] for x in o}   # decimal odds
            for name, p in raw.items():
                totals[name] = totals.get(name, 0) + p / sum(raw.values())
            n += 1
    if n < MIN_BOOKS:
        return {}, n
    return {k: v / n for k, v in totals.items()}, n

def cost_with_fee(price, contracts=100):
    """Price per contract including Kalshi's standard taker fee."""
    fee = math.ceil(round(0.07 * contracts * price * (1 - price) * 100, 6)) / 100
    return price + fee / contracts

def ticker_date(event_ticker):
    # KXNBAGAME-26DEC23GSWLAC -> 2026-12-23
    return datetime.strptime(event_ticker.split("-")[1][:7], "%y%b%d").date()

def find_edges(sport, games, markets, now):
    events = {}
    for m in markets:
        events.setdefault(m["event_ticker"], []).append(m)
    found, matched = [], 0
    for game in games:
        start = datetime.fromisoformat(game["commence_time"].replace("Z", "+00:00"))
        if start <= now:          # skip games already under way
            continue
        teams = [game["home_team"], game["away_team"]]
        for ticker, sides in events.items():
            if ticker_date(ticker) != start.astimezone(ET).date():
                continue
            pairs = []
            for m in sides:
                hit = [t for t in teams if t.startswith(m.get("yes_sub_title") or "?")]
                if len(hit) == 1:
                    pairs.append((hit[0], m))
            if {t for t, _ in pairs} != set(teams):
                continue
            matched += 1
            fair, books = fair_chances(game)
            for team, m in pairs:
                price = float(m.get("yes_ask_dollars") or 0)
                if team not in fair or not 0 < price < 1:
                    continue
                cost = cost_with_fee(price)
                edge = fair[team] - cost
                if edge >= MIN_EDGE:
                    found.append({"sport": sport, "team": team, "price": price,
                                  "cost": cost, "fair": fair[team], "edge": edge,
                                  "books": books, "start": start,
                                  "ticker": m["ticker"],
                                  "game": f'{game["away_team"]} at {game["home_team"]}'})
            break
    return found, matched

def message(a, now):
    return (f'**{a["sport"]}: {a["team"]}** ({a["game"]})\n'
            f'Starts {a["start"].astimezone(ET):%a %b %d, %I:%M %p} ET\n'
            f'Kalshi ask {a["price"]*100:.0f}c, {a["cost"]*100:.1f}c with fee\n'
            f'Sportsbook fair chance {a["fair"]*100:.1f}% ({a["books"]} books)\n'
            f'Estimated edge {a["edge"]*100:.1f}c per contract. Not a sure win.\n'
            f'Ticker {a["ticker"]}, checked {now.astimezone(ET):%I:%M %p} ET')

def main():
    if "--test" in sys.argv:
        post_discord("Test: your odds alert is connected.")
        return
    key = os.environ["ODDS_API_KEY"]
    now = datetime.now(timezone.utc)
    alerts, failed = [], 0
    for sport, (series, odds_key) in SPORTS.items():
        try:
            q = urllib.parse.urlencode({"apiKey": key, "regions": "us",
                                        "markets": "h2h", "oddsFormat": "decimal"})
            games, headers = get(f"https://api.the-odds-api.com/v4/sports/{odds_key}/odds/?{q}")
            markets = kalshi_markets(series)
            found, matched = find_edges(sport, games, markets, now)
            alerts += found
            print(f"{sport}: {len(games)} sportsbook games, {len(markets)} Kalshi markets, "
                  f"{matched} matched, {len(found)} alerts, "
                  f"{headers.get('x-requests-remaining')} credits left")
        except Exception as e:      # never print the URL, it holds the key
            failed += 1
            print(f"{sport} failed: {type(e).__name__} {getattr(e, 'code', '')}")
    for a in sorted(alerts, key=lambda a: -a["edge"])[:MAX_ALERTS]:
        post_discord(message(a, now))
    if failed:
        sys.exit(1)

if __name__ == "__main__":
    main()
