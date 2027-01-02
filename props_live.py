"""Live stat-sheet tracker: posts at 6:00 and at the end of every quarter. Alerts only."""
import json, os, time
from odds_alert import get
from upsets import post
from props_watch import plain

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"

def checkpoint(state, period, clock):
    """0 before the first mark, then 1 per half quarter. 99 when final."""
    if state == "post":
        return 99
    if state != "in" or period < 1:
        return 0
    half = 360 if period <= 4 else 150
    return 2 * (period - 1) + (clock <= half) + (clock <= 0)

def label(state, period, clock):
    if state == "post":
        return "Final"
    name = f"Q{period}" if period <= 4 else f"OT{period - 4}"
    if clock <= 0:
        return "Halftime" if period == 2 else f"End of {name}"
    return f"{name} {int(clock // 60)}:{int(clock % 60):02d}"

def box(summary):
    players = {}
    for team in summary.get("boxscore", {}).get("players", []):
        for block in team.get("statistics", []):
            for a in block.get("athletes", []):
                row = dict(zip(block.get("labels", []), a.get("stats") or []))
                row["dnp"] = bool(a.get("didNotPlay"))
                players[plain(a["athlete"]["displayName"])] = row
    return players

def find(players, name):
    words = plain(name).split()
    for who, row in players.items():
        if all(w in who.split() for w in words):
            return row
    return None

def num(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0

def leg_line(name, stat, line, row, state, elapsed, margin):
    tag = f"{name} {line}+ {stat}"
    if row["dnp"]:
        return f"\u26aa {tag}: has not played"
    have, mins, fouls = num(str(row.get(stat, "")).split("-")[0]), num(row.get("MIN")), num(row.get("PF"))
    if have >= line:
        return f"\u2705 {tag}: HIT with {have}"
    if state == "post":
        return f"\u274c {tag}: finished with {have} in {mins} min"
    pace = have * max(48, elapsed) / elapsed if elapsed else 0
    why = []
    if elapsed >= 12 and mins < elapsed * 0.5:
        why.append(f"only {mins} of {elapsed:.0f} min played")
    if fouls >= 5 or (fouls >= 3 and elapsed <= 30):
        why.append(f"foul trouble ({fouls})")
    made, _, tried = str(row.get("FG", "")).partition("-")
    if stat == "PTS" and num(tried) >= 5 and num(made) / num(tried) < 0.4:
        why.append(f"shooting {made}-{tried}")
    if margin >= 18 and elapsed >= 24:
        why.append(f"{margin}-point game, starters may sit")
    if elapsed < 9:
        mark, word = "\u23f3", "early"
    elif pace >= line and not why:
        mark, word = "\U0001f7e2", "on track"
    elif pace >= line * 0.8:
        mark, word = "\U0001f7e1", "close"
    else:
        mark, word = "\U0001f534", "off track"
        why = why or [f"on pace for about {pace:.0f}"]
    extra = f" ({'; '.join(why)})" if why else ""
    return f"{mark} {tag}: {have}, needs {line - have} more, {word}{extra}"

def round_once(sheet, date, seen, send):
    """Check every game once. Returns True when all games are final."""
    events = get(f"{ESPN}/scoreboard?dates={date}")[0].get("events", [])
    done = bool(events)
    for ev in events:
        comp, st = ev["competitions"][0], ev["status"]
        state, period, clock = st["type"]["state"], st.get("period", 0), float(st.get("clock") or 0)
        mark = checkpoint(state, period, clock)
        if mark != 99:
            done = False
        if mark <= seen.get(ev["id"], 0):
            continue
        players = box(get(f"{ESPN}/summary?event={ev['id']}")[0])
        scores = [(c["team"]["abbreviation"], num(c.get("score"))) for c in comp["competitors"]]
        margin = abs(scores[0][1] - scores[-1][1])
        elapsed = 12 * min(period, 4) - clock / 60 if period <= 4 else 48 + 5 * (period - 4) - clock / 60
        lines = []
        for name, stat, line, *_ in sheet["legs"]:
            row = find(players, name)
            if row:
                lines.append(leg_line(name, stat, line, row, state, elapsed, margin))
        if lines:
            send(f"{scores[-1][0]} {scores[-1][1]}, {scores[0][0]} {scores[0][1]} | {label(state, period, clock)}", lines)
        if players:
            seen[ev["id"]] = mark
    return done

def main():
    sheet = json.load(open("props.json"))
    d = sheet["day"]  # like 27JAN01
    date = f"20{d[:2]}{'JANFEBMARAPRMAYJUNJULAUGSEPOCTNOVDEC'.index(d[2:5]) // 3 + 1:02d}{d[5:]}"
    test = os.environ.get("TEST_DATE")
    if test:
        events = get(f"{ESPN}/scoreboard?dates={test}")[0]["events"]
        players = box(get(f"{ESPN}/summary?event={events[0]['id']}")[0])
        print(len(events), "games,", len(players), "players in first box score")
        for name, row in list(players.items())[:3]:
            print(leg_line(name, "PTS", 10, row, "in", 30, 5))
        return
    try:
        seen = json.load(open("live_seen.json"))
    except Exception:
        seen = {}
    if seen.get("_on") != date:
        post("Live tracker is on", ["Updates for your stat sheet at 6:00 and the end of every quarter."])
        seen["_on"] = date
    end = time.time() + float(os.environ.get("HOURS") or 5.8) * 3600
    while time.time() < end:
        try:
            done = round_once(sheet, date, seen, post)
            json.dump(seen, open("live_seen.json", "w"))
            if done:
                print("all games final")
                break
        except Exception as e:
            print("round failed:", type(e).__name__, getattr(e, "code", ""))
        time.sleep(30)

if __name__ == "__main__":
    main()
