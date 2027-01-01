"""Post new daily tennis reports from reports/ to Discord."""
import json, os, sys, time, urllib.request

def chunks(text, size=1900):
    part = ""
    for line in text.splitlines():
        while len(line) > size:
            if part:
                yield part
                part = ""
            yield line[:size]
            line = line[size:]
        if len(part) + len(line) + 1 > size:
            yield part
            part = ""
        part += line + "\n"
    if part.strip():
        yield part

for path in sys.argv[1:]:
    for c in chunks(open(path, encoding="utf-8").read()):
        req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"],
            data=json.dumps({"username": "17", "content": c, "flags": 4}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "odds-alert/1.0"})
        urllib.request.urlopen(req, timeout=30).close()
        time.sleep(1)
