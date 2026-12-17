"""Asks the router a question from inside the cluster. usage: ask.py KEY [--repeat SECONDS]"""

import json
import sys
import time
import urllib.error
import urllib.request

URL = "http://jev-router:8100/api/chat/stream"
QUESTION = json.dumps({"question": "How do I set up this router?"}).encode()


def ask(key):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        with urllib.request.urlopen(urllib.request.Request(URL, QUESTION, headers), timeout=4) as r:
            events = [json.loads(line) for line in r]
            return f"{r.status} {events[0].get('route')} {events[-1]['type']}"
    except urllib.error.HTTPError as error:
        return str(error.code)
    except OSError as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return "unreachable"


if __name__ == "__main__":
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 0
    until = time.monotonic() + seconds
    while True:
        print(ask(sys.argv[1]), flush=True)
        if time.monotonic() >= until:
            break
        time.sleep(2.1)  # under the router's 30 requests a minute
