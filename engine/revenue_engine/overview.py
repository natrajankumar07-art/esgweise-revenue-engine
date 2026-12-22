"""One report across every workspace. Each workspace is read by its own `rev`
process, so keys and databases never meet; only the summaries are joined here.
Reads and prints. It approves, sends and changes nothing."""
from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

MARK = "REV-SUMMARY "


def read(rev: Path, name: str) -> dict:
    """One workspace's summary, or why it couldn't be read. Never left out."""
    try:
        r = subprocess.run([str(rev), name, "summary"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        line = next((x for x in r.stdout.splitlines() if x.startswith(MARK)), "")
        if r.returncode == 0 and line:
            return {"id": name, **json.loads(line[len(MARK):])}
        why = (r.stderr.strip().splitlines() or ["no summary came back"])[-1]
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        why = f"{type(e).__name__}"
    return {"id": name, "error": why[:300]}


def table(head: list[str], rows: list[list]) -> list[str]:
    cells = [[str(c).replace("|", "/").replace("\n", " ") for c in r] for r in [head, *rows]]
    wide = [max(len(r[i]) for r in cells) for i in range(len(head))]
    out = ["| " + " | ".join(c.ljust(w) for c, w in zip(r, wide)) + " |" for r in cells]
    return [out[0], "|" + "|".join("-" * (w + 2) for w in wide) + "|", *out[1:]]


def render(got: list[dict]) -> str:
    ok, bad = [w for w in got if "error" not in w], [w for w in got if "error" in w]
    L = [f"# All businesses, {date.today().isoformat()}", ""]
    if bad:
        L += ["**INCOMPLETE. These could not be read, so every total below leaves them out:**",
              *[f"- {w['id']}: {w['error']}" for w in bad], ""]
    L += table(["Business", "Accounts", "Approved", "Contacts", "Confirmed", "Introductions", "Leads", "Meetings", "Open value", "Won value", "Emails sent", "Sending"],
               [[w["workspace"], len(w["accounts"]), sum(a["target"] == "approved" for a in w["accounts"]),
                 sum(a["contacts"] for a in w["accounts"]), sum(a["confirmed"] for a in w["accounts"]), len(w["intros"]),
                 w["results"]["qualified"], w["results"]["meetings"], f"{w['results']['open_value']:,} {w['currency']}",
                 f"{w['results']['won_value']:,} {w['currency']}", w["emails_sent"], "paused" if w["paused"] else "ON"] for w in ok])
    L += ["", "Confirmed = job seen on a dated source in the last few months. Values are only what was typed in, never a forecast."]

    L += ["", "## Accounts", ""]
    L += table(["Business", "Account", "Tier", "Fit", "Confirmed contacts", "Waiting for"],
               [[w["workspace"], a["name"], a["tier"], a["fit"], f"{a['confirmed']} of {a['contacts']}", a["waiting"]] for w in ok for a in w["accounts"]])
    L += ["", "Fit says how well an account matches what we sell. It does not say they want to buy."]

    for who, title in (("you", "Waiting on you"), ("founder", "Waiting on the founder"), ("adviser", "Waiting on outside advice")):
        asked = {}                                  # the same line from two businesses is one line
        for w in ok:
            for x in w["asks"].get(who, []):
                asked.setdefault(x, []).append(w["workspace"])
        L += ["", f"## {title}", "", *([f"- {', '.join(n)}: {x}" for x, n in asked.items()] or ["- Nothing"])]

    L += ["", "## Open proposals", "", *([f"- {w['workspace']}: {x}" for w in ok for x in w["proposals"]] or ["- None"])]
    L += ["", "## Where results came from", "", *([f"- {w['workspace']}, {k}: " + ", ".join(f"{n.replace('_', ' ')} {v:,}" for n, v in r.items()) for w in ok for k, r in w["by_source"].items()] or ["- No activity yet"])]
    L += ["", "## Introductions", "", *([f"- {x}" for w in ok for x in w["intros"]] or ["- None recorded yet"])]

    seen = Counter(a["domain"] for w in ok for a in w["accounts"] if a["domain"])
    both = [f"- {d}: " + ", ".join(w["workspace"] for w in ok if any(a["domain"] == d for a in w["accounts"])) for d, n in seen.items() if n > 1]
    if both:
        L += ["", "## Same company in two businesses: agree who goes first", "", *both]
    return "\n".join(L) + "\n"


def main(argv: list[str]) -> int:
    rev, spaces, args = Path(argv[0]), Path(argv[1]).resolve(), argv[2:]
    if args not in (["report"], ["report", "--save"]):
        print("Across all businesses there are two commands:  ./rev all report [--save]   and   ./rev all pilot", file=sys.stderr)
        return 2
    names = sorted(p.parent.name for p in spaces.glob("*/revenue.yaml"))
    if not names:
        print(f"No workspaces in {spaces}", file=sys.stderr)
        return 2
    with ThreadPoolExecutor(len(names)) as pool:
        got = list(pool.map(lambda n: read(rev, n), names))
    text = render(got)
    print(text)
    if args[1:]:
        out = spaces.parent / "reports" / f"{date.today().isoformat()}-all-businesses.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Saved: {out}")
    return 1 if any("error" in w for w in got) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
