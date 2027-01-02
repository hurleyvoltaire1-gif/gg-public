"""PrizePicks value finder: grades past picks, then scans. Alerts only, never enters."""
import calendar, json, os, re, unicodedata, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from odds_alert import get

API = "https://api.the-odds-api.com/v4/sports"
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
SPORTS = {"NBA": ("basketball_nba", "player_points,player_rebounds", "basketball/nba"),
          "NFL": ("americanfootball_nfl", "player_pass_yds,player_reception_yds", "football/nfl"),
          "NHL": ("icehockey_nhl", "player_shots_on_goal,player_points", "hockey/nhl")}
BOOKS = "prizepicks,pinnacle,draftkings,fanduel,betmgm"   # up to 10 books cost one region
PAYOUT, BASE_CHANCE, LOG_CHANCE, MIN_BOOKS = 6.0, 0.57, 0.54, 2
WINDOW = timedelta(hours=5.5)
RESERVE, OTHER_PER_DAY, DAY_CAP = 20, 4, 36   # OTHER_PER_DAY is kept for game-odds alerts
ET = ZoneInfo("America/New_York")
PICKS = "data/picks.json"

def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))

def clean(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z ]", "", s.replace("-", " ")).split()
    return " ".join(w for w in words if w not in ("jr", "sr", "ii", "iii", "iv"))

def post(title, lines):
    body = {"username": "17", "embeds": [{"title": title, "color": 0x2ECC71,
            "description": "\n".join(lines)[:4000]}]}
    req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "odds-alert/1.0"})
    urllib.request.urlopen(req, timeout=30).close()

def load():
    try:
        return json.load(open(PICKS))
    except Exception:
        return []

def save(picks):
    os.makedirs("data", exist_ok=True)
    json.dump(picks, open(PICKS, "w"), indent=1)

# ---------- grading ----------
def actual(box, sport, stat, player):
    """The player's final number, or None if he did not play."""
    for team in box.get("boxscore", {}).get("players", []):
        for group in team.get("statistics", []):
            if sport == "NFL" and group.get("name") != {"player_pass_yds": "passing",
                                                       "player_reception_yds": "receiving"}[stat]:
                continue
            cols = group.get("keys") if sport == "NHL" else group.get("labels")
            for a in group.get("athletes", []):
                if clean(a.get("athlete", {}).get("displayName")) != clean(player) or not a.get("stats"):
                    continue
                row = dict(zip(cols or [], a["stats"]))
                if sport == "NBA":
                    return float(row["PTS" if stat == "player_points" else "REB"])
                if sport == "NFL":
                    return float(row["YDS"])
                if stat == "player_shots_on_goal":
                    return float(row["shotsTotal"])
                return float(row["goals"]) + float(row["assists"])
    return None

def find_game(pick, cache):
    path = SPORTS[pick["sport"]][2]
    day = when(pick["start"]).astimezone(ET).strftime("%Y%m%d")
    if (path, day) not in cache:
        cache[(path, day)] = get(f"{ESPN}/{path}/scoreboard?dates={day}")[0].get("events", [])
    wanted = {clean(t).split()[-1] for t in pick["teams"]}
    for e in cache[(path, day)]:
        names = {clean(c["team"]["displayName"]).split()[-1]
                 for c in e["competitions"][0]["competitors"]}
        if names == wanted:
            return e
    return None

def grade(picks, now):
    """Fill in results for finished games. Returns the picks graded this time."""
    cache, boxes, done = {}, {}, []
    for p in picks:
        if p.get("result") or when(p["start"]) > now - timedelta(hours=4):
            continue
        try:
            e = find_game(p, cache)
            if not e or not e.get("status", {}).get("type", {}).get("completed"):
                if when(p["start"]) < now - timedelta(days=4):
                    p["result"] = "void"
                continue
            if e["id"] not in boxes:
                boxes[e["id"]] = get(f"{ESPN}/{SPORTS[p['sport']][2]}/summary?event={e['id']}")[0]
            value = actual(boxes[e["id"]], p["sport"], p["stat"], p["player"])
            if value is None:
                p["result"] = "void"
            elif value == p["line"]:
                p["result"] = "push"
            else:
                p["result"] = "hit" if (value > p["line"]) == (p["side"] == "More") else "miss"
            p["actual"] = value
            done.append(p)
        except Exception as ex:
            print("could not grade", p["player"], type(ex).__name__)
    return done

def settled(picks):
    return [p for p in picks if p.get("result") in ("hit", "miss")]

def lessons(picks):
    """(minimum chance to recommend, stats to skip) learned from graded picks."""
    graded = settled(picks)
    minimum, skip = BASE_CHANCE, set()
    if len(graded) >= 50:
        promised = sum(p["chance"] for p in graded) / len(graded)
        got = sum(p["result"] == "hit" for p in graded) / len(graded)
        if promised - got > 0.02:       # overconfident: ask for more
            minimum += min(promised - got, 0.06)
    for stat in {p["stat"] for p in graded}:
        rows = [p for p in graded if p["stat"] == stat]
        if len(rows) >= 30 and sum(p["result"] == "hit" for p in rows) / len(rows) < 0.5:
            skip.add(stat)
    return minimum, skip

def report_card(picks, fresh):
    graded = settled(picks)
    hits = sum(p["result"] == "hit" for p in graded)
    minimum, skip = lessons(picks)
    lines = [f"{p['result'].upper()}: {p['player']} {p['side']} {p['line']} {nice(p['stat'])} (got {p['actual']})"
             for p in sorted(fresh, key=lambda x: -x["chance"])[:12] if p["result"] != "void"]
    if graded:
        promised = sum(p["chance"] for p in graded) / len(graded)
        lines += ["", f"All time: {hits}/{len(graded)} hit ({hits/len(graded)*100:.0f}%), "
                      f"expected {promised*100:.0f}%. Need 55% to break even on 6x 3-picks.",
                  f"Now requiring {minimum*100:.0f}% per pick" +
                  (f"; skipping {', '.join(nice(s) for s in skip)}" if skip else "") +
                  ("" if len(graded) >= 50 else f" (adjusts after 50 graded, {len(graded)} so far)")]
    return lines

def nice(stat):
    return stat.replace("player_", "").replace("_", " ")

SLIPS = "data/slips.json"
PERIODS = (("Yesterday", 1), ("Week", 7), ("Month", 30), ("Quarter", 91), ("Half year", 182), ("Year", 365))

def load_slips():
    try:
        return json.load(open(SLIPS))
    except Exception:
        return []

def save_slips(slips):
    os.makedirs("data", exist_ok=True)
    json.dump(slips, open(SLIPS, "w"), indent=1)

def returned(slip):
    """Units back on a 1 unit 3-pick Power Play, or None while still open."""
    results = [leg.get("result") for leg in slip["legs"]]
    if "miss" in results:
        return 0.0
    if None in results:
        return None
    return {3: PAYOUT, 2: 3.0}.get(results.count("hit"), 1.0)   # pushes and DNPs drop a leg

def roi_report(slips, now):
    today = now.astimezone(ET).date()
    done = [((today - when(s["legs"][-1]["start"]).astimezone(ET).date()).days, returned(s))
            for s in slips]
    lines = []
    for name, days in PERIODS:
        rows = [back for age, back in done if back is not None and 1 <= age <= days]
        if not rows:
            lines.append(f"**{name}:** no finished slips")
            continue
        net = sum(rows) - len(rows)
        lines.append(f"**{name}:** {sum(b > 1 for b in rows)}/{len(rows)} slips won, "
                     f"{net:+.1f} units, ROI {net / len(rows) * 100:+.0f}%")
    waiting = sum(back is None for _, back in done)
    return lines + ["", f"Still open: {waiting}. Counts 1 unit on every suggested slip at 6x.",
                    "These are not your own entries, and your app payout may differ."]

# ---------- scanning ----------
def fair_picks(event, tally=None):
    tally = [0, 0, 0.0] if tally is None else tally
    """Every PrizePicks line that at least MIN_BOOKS sportsbooks also price."""
    lines, prices = {}, {}
    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            for o in market.get("outcomes", []):
                key = (market["key"], o.get("description"), o.get("point"))
                if book["key"] == "prizepicks":
                    lines.setdefault(key, {})[o.get("name")] = (
                        o.get("link") or market.get("link") or book.get("link"))
                else:
                    prices.setdefault(key, {}).setdefault(book["key"], {})[o["name"]] = o["price"]
    out = []
    tally[0] += len(lines)
    for key in lines:
        overs = []
        for sides in prices.get(key, {}).values():
            if "Over" in sides and "Under" in sides:
                a, b = 1 / sides["Over"], 1 / sides["Under"]
                overs.append(a / (a + b))          # take out the bookmaker's cut
        if len(overs) < MIN_BOOKS:
            continue
        over = sum(overs) / len(overs)
        tally[1] += 1
        tally[2] = max(tally[2], over, 1 - over)
        side, chance = ("More", over) if over >= 0.5 else ("Less", 1 - over)
        if chance >= LOG_CHANCE:
            stat, player, point = key
            out.append(dict(chance=chance, player=player, side=side, line=point, stat=stat,
                            books=len(overs), link=lines[key].get("Over" if side == "More" else "Under")))
    return out

def build(picks):
    """Best three picks, each from a different game."""
    chosen, games = [], set()
    for p in sorted(picks, reverse=True, key=lambda x: x["chance"]):
        if p["game"] not in games:
            chosen.append(p)
            games.add(p["game"])
        if len(chosen) == 3:
            return chosen
    return []

def allowance(remaining, now, slate):
    """Credits to spend now: share what is left over the month, more on big slates."""
    today = now.astimezone(ET)
    days = calendar.monthrange(today.year, today.month)[1] - today.day + 1
    fair = max(remaining - RESERVE - OTHER_PER_DAY * days, 0) / days
    weight = 1.0
    if slate.get("NFL", 0) >= 8:
        weight = 3.0
    elif slate.get("NBA", 0) >= 8:
        weight = 1.6
    elif sum(slate.values()) <= 3:
        weight = 0.5
    return min(int(fair * weight), DAY_CAP, max(remaining - RESERVE, 0))

def label(p):
    text = (f"**{p['player']}** {p['side']} {p['line']} {nice(p['stat'])}: "
            f"{p['chance']*100:.1f}% ({p['books']} books), {p['sport']}")
    return text + (f" · [Open in PrizePicks]({p['link']})" if p.get("link") else "")

def scan(history, key, now):
    queues, remaining = {}, None
    for name, (sport, _, _) in SPORTS.items():
        try:
            events, headers = get(f"{API}/{sport}/events?apiKey={key}")      # free
        except Exception as e:
            print(name, "failed:", type(e).__name__, getattr(e, "code", ""))
            continue
        left = headers.get("x-requests-remaining")
        remaining = int(float(left)) if left else remaining
        queues[name] = sorted((e for e in events if now < when(e["commence_time"]) < now + WINDOW),
                              key=lambda e: e["commence_time"])
    if queues.get("NBA") or queues.get("NFL"):
        queues.pop("NHL", None)          # NHL only when there is no NBA or NFL
    slate = {n: len(q) for n, q in queues.items() if q}
    if not slate:
        print("no games starting soon")
        return
    if remaining is None:
        remaining = 150
    budget = int(os.environ.get("MAX_CREDITS") or 0) or allowance(remaining, now, slate)
    print("slate", slate, "credits left", remaining, "budget", budget)
    minimum, skip = lessons(history)
    found, used, checked = [], 0, 0
    tally = [0, 0, 0.0]
    while used < budget and any(queues.values()):
        for name, queue in queues.items():
            if not queue or used >= budget:
                continue
            e = queue.pop(0)
            sport, markets, _ = SPORTS[name]
            wanted = [m for m in markets.split(",") if m not in skip][:budget - used]
            if not wanted:
                queue.clear()
                continue
            q = urllib.parse.urlencode({"apiKey": key, "bookmakers": BOOKS, "markets": ",".join(wanted),
                                        "oddsFormat": "decimal", "includeLinks": "true"})
            try:
                data, headers = get(f"{API}/{sport}/events/{e['id']}/odds?{q}")
            except Exception as ex:
                print(name, "failed:", type(ex).__name__, getattr(ex, "code", ""))
                queue.clear()
                continue
            used += int(float(headers.get("x-requests-last") or 0))
            checked += 1
            books = sorted(b["key"] for b in data.get("bookmakers", []))
            print(e["away_team"], "at", e["home_team"], "books:", books)
            for p in fair_picks(data, tally):
                p.update(sport=name, start=e["commence_time"], game=e["id"],
                         teams=[e["away_team"], e["home_team"]])
                found.append(p)
    print(f"checked {checked} games, used {used} credits, {len(found)} picks logged")
    seen_line = (f"PrizePicks lines: {tally[0]}. Priced by {MIN_BOOKS}+ sportsbooks at the same number: "
                 f"{tally[1]}. Best chance: {tally[2]:.1%}.")
    print(seen_line)
    known = {(p["game"], p["player"], p["stat"]) for p in history}
    history += [p for p in found if (p["game"], p["player"], p["stat"]) not in known]
    good = [p for p in found if p["chance"] >= minimum]
    slip = build(good)
    if slip:
        slips = load_slips()
        ids = sorted(f"{p['game']}|{p['player']}|{p['stat']}" for p in slip)
        if not any(s["id"] == ids for s in slips):
            save_slips(slips + [{"id": ids, "legs": [dict(p) for p in slip]}])
        all_three = slip[0]["chance"] * slip[1]["chance"] * slip[2]["chance"]
        post("PrizePicks 3-pick", [label(p) for p in slip] + ["",
             f"All three hit: {all_three*100:.1f}% (break-even at 6x is 16.7%)",
             f"Estimated value: {(PAYOUT*all_three-1)*100:+.0f}% per entry, if the payout is a full 6x",
             "Check each line and the payout in the app first. An estimate, not a sure thing."])
    else:
        post("PrizePicks: no 3-pick right now",
             [f"Checked {checked} games. Fewer than three picks from different games cleared {minimum:.0%}.", seen_line]
             + [label(p) for p in sorted(good, reverse=True, key=lambda x: x["chance"])[:3]])

def main():
    now = datetime.now(timezone.utc)
    history, slips = load(), load_slips()
    fresh = grade(history, now)
    grade([leg for s in slips for leg in s["legs"]], now)
    save_slips(slips)
    if any(p["result"] != "void" for p in fresh):
        post("PrizePicks results", report_card(history, fresh))
    if os.environ.get("MODE") == "grade":
        post("PrizePicks ROI", roi_report(slips, now))
    save(history)
    if os.environ.get("MODE") != "grade":
        scan(history, os.environ["ODDS_API_KEY"], now)
        save(history)

if __name__ == "__main__":
    main()
