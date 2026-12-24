"""One record per account: is it worth work now, why, and what isn't known.

Everything comes from this workspace's own book. A missing fact is written as
missing and never helps an account. The `campaign` part is what a brief, a
message or a post may use later; building it sends and changes nothing."""
from __future__ import annotations

from datetime import date

from revenue_engine.core import _age, founder_approved, passed

CALLS = ("qualified", "in hand", "research first", "weak fit", "no evidenced need", "rejected", "do not contact")
NONE = "no evidence available"


def _kind_of_proof(book, domain: str, e: dict) -> str:
    """How far a claim can be trusted. 'verified' = read at the company, a
    regulator or an exchange. It is not a promise that the claim is still true."""
    if e["kind"] == "unverified":
        return "unverified"
    if _age(e.get("as_of") or e["seen_on"]) > book.settings.get("evidence_max_age_days", 400):
        return "out of date"
    if e["kind"] == "observed_gap":
        return "inferred"
    return "verified" if book.quality(domain, e["source_url"]) == 1.0 else "reported by others"


def _timing(ev: list[dict]) -> tuple[int, dict]:
    """Order (0 = act first) and the check. Interest beats a date; a passed date is worse than none."""
    live = [e for e in ev if e["kind"] in ("intent", "trigger") and e["proof"] in ("verified", "reported by others") and not e["passed"]]
    sure = [e for e in live if e["proof"] == "verified"]
    for order, status, hits in ((0, "met", [e for e in sure if e["kind"] == "intent"]),
                                (1, "met", [e for e in sure if e["due"]]),
                                (2, "partly", live)):
        if hits:
            first = min(hits, key=lambda e: e["due"] or "9999")
            return order, {"status": status, "note": first["claim"] + (f" (due {first['due']})" if first["due"] else "")}
    old = [e for e in ev if e["passed"] and e["due"]]
    if old:
        return 4, {"status": "not met", "note": f"too late, due {old[-1]['due']}: {old[-1]['claim']}"}
    return 3, {"status": "unknown", "note": NONE}


async def _one(book, state, r: dict) -> tuple[tuple, dict]:
    s, cid = book.settings, r["company_id"]
    domain = book.domain(r)
    ev = [{"id": e["id"], "kind": e["kind"], "claim": e["claim"], "service": e.get("service") or "", "proof": _kind_of_proof(book, domain, e),
           "source_url": e["source_url"], "as_of": e.get("as_of") or "", "seen_on": e["seen_on"], "due": e.get("due") or "", "passed": passed(e)}
          for e in book.rows("SELECT * FROM evidence WHERE company_id=? ORDER BY id", (cid,))]
    listed = {b["prospect_id"]: b for b in book.rows("SELECT * FROM buyers WHERE company_id=?", (cid,))}
    people = [p for p in await state.get_contacts_for_company(cid) if p.id in listed and p.status != "opted_out"
              and not book.opted_out(domain, p.email, p.first_name, p.last_name)]
    closed = book.opted_out(domain)
    buyers = [{"name": p.full_name(), "title": p.title, "role": listed[p.id]["role"], "current": book.current(listed[p.id]),
               "source_url": listed[p.id]["source_url"], "as_of": listed[p.id].get("as_of") or ""} for p in people]
    stands = {p.id: await book.standing(state, p.id) for p in people}
    open_ = [b for b, p in zip(buyers, people) if stands[p.id][0] != "over"]
    want = s.get("required_roles", ["champion", "economic_buyer", "evaluator"])
    have, sure = ({b["role"] for b in open_ if b["current"] or any_} & set(want) for any_ in (True, False))
    gone = [x.replace("_", " ") for x in want if x not in have]

    needs, offer = book._needs(cid), book.offer(cid)
    top = next((e for e in ev if needs and e["id"] == needs[0][1]["id"]), None)
    order, timing = _timing(ev)
    steps = [(i["decision"], i["detail"]["via"], p.full_name()) for p in people if (i := book.intro_of(p.id))]
    route = next((x for want_ in ("introduced", "agreed", "asked", "to_ask") for x in steps if x[0] == want_), None)
    # A plan that may be over is not a current need. Training plans run for a year at most.
    may_be_over = [e for e in ev if e["kind"] == "stated_need" and not e["due"] and s.get("plans_need_end_date", False)]
    undated = top in may_be_over
    checks = {
        "need": {"status": "unknown", "note": NONE} if top is None else
                {"status": "partly", "note": f"plan has no end date, so it may be over, {top['service']}: {top['claim']}"} if undated else
                {"status": "met" if top["kind"] == "stated_need" and top["proof"] == "verified" else "partly", "note": f"{top['proof']}, {top['service']}: {top['claim']}"},
        "fit": {"status": {"A": "met", "B": "met", "C": "not met"}.get(r["tier"], "unknown"), "note": f"{r['total']}/100, tier {r['tier']}"},
        "buyer": {"status": "met" if sure else "partly" if have else "unknown",
                  "note": f"{len(sure)} of {len(want)} key roles confirmed as current" + (f"; not found: {', '.join(gone)}" if gone else "")},
        "timing": timing,
        "route": {"status": "unknown", "note": "nobody recorded who could introduce us"} if not steps else
                 {"status": "not met", "note": "introductions tried: " + ", ".join(f"{via}, {d.replace('_', ' ')}" for d, via, _ in steps)} if route is None else
                 {"status": "met" if route[0] == "introduced" else "partly", "note": f"{route[2]} via {route[1]}: {route[0].replace('_', ' ')}"},
    }
    call = ("do not contact" if closed else "rejected" if r["target"] == "rejected" else "in hand" if any(x == "in hand" for x, _ in stands.values()) else "no evidenced need" if top is None else "weak fit" if r["tier"] == "C"
            else "qualified" if checks["need"]["status"] == "met" and sure and not any(e["kind"] == "incumbent" and e["proof"] != "out of date" for e in ev) else "research first")
    rec = {
        "workspace": s["slug"], "made_on": date.today().isoformat(),
        "account": {"name": r["name"], "domain": domain, "country": s["countries"][r["country"]]["name"], "segment": r["segment"]},
        "call": call, "your_decision": r["target"], "fit": r["total"], "tier": r["tier"], "checks": checks,
        "buying_intent": [e for e in ev if e["kind"] == "intent" and not e["passed"] and e["proof"] != "out of date"] or NONE,
        "triggers": [e for e in ev if e["kind"] == "trigger"] or NONE,
        "so_far": [f"{p.full_name()}: {stands[p.id][1]}" for p in people if stands[p.id][0]],
        "buyers": buyers or NONE, "roles_not_found": gone,
        # Questions that stop every account in this workspace, whatever its call.
        "answer_first": [f"{q['who']}: {q['ask']}" for q in s.get("open_questions") or [] if q.get("first")],
        "already_there": [e["claim"] for e in ev if e["kind"] in ("incumbent", "assurer") and e["proof"] != "out of date"],
        "evidence": ev,
        "not_known": ([f"do not contact: {closed} was told not to write to this company"] if closed else [])
                     + (["when the plan ends"] if undated else [])
                     + [f"{k}: {c['note']}" for k, c in checks.items() if c["status"] == "unknown"]
                     + ([] if any(e["kind"] == "intent" and not e["passed"] and e["proof"] != "out of date" for e in ev) else [f"buying intent: {NONE}"])
                     + [e["claim"] for e in ev if e["proof"] == "unverified"],
        "campaign": {"service": NONE} if top is None else {
            "service": offer["service"], "problem": offer["problem"], "outcome": offer["outcome"],
            "free_help": offer["educational"], "offer": offer["consideration"], "offer_note": offer.get("note", ""), "founder_approved_offer": founder_approved(offer),
            # The only claims a message may state as fact. Inferred ones are questions to ask, not facts to tell.
            "may_state": [{"claim": e["claim"], "source_url": e["source_url"]} for e in ev
                          if e["proof"] == "verified" and e["kind"] in ("stated_need", "trigger", "intent") and not e["passed"] and e not in may_be_over],
            "ask_do_not_state": [e["claim"] for e in ev if e["proof"] == "inferred" or (e in may_be_over and e["proof"] == "verified")],
            "write_to": [f"{b['name']}, {b['title']} ({b['role'].replace('_', ' ')})" for b, p in zip(buyers, people) if b["current"] and not stands[p.id][0] and call != "in hand"] or NONE,
            "cold_email": r["cold_contact"], "why_blocked": book.cold_verdict(cid, next((p.id for free in (True, False) for p in people if book.current(listed[p.id]) and (not free or not stands[p.id][0])), "")) or "each person is checked again before sending",
        },
    }
    way = {"met": 0, "partly": 1, "unknown": 2, "not met": 3}[checks["route"]["status"]]
    return (CALLS.index(call), order, way, -r["total"], r["name"]), rec


async def build(book, state) -> list[dict]:
    got = sorted([await _one(book, state, r) for r in book.rank()], key=lambda x: x[0])
    return [{"priority": n, **rec} for n, (_, rec) in enumerate(got, 1)]


def render(recs: list[dict]) -> str:
    L = [f"  BEFORE ANY CONTACT, {x}" for x in (recs[0]["answer_first"] if recs else [])]
    for r in recs:
        L += ["", f"  {r['priority']}. {r['account']['name']}: {r['call'].upper()}   fit {r['fit']}/100   [{r['workspace']}]"]
        L += [f"       {k:<7}{c['status']:<9}{c['note']}" for k, c in r["checks"].items()]
        if r["so_far"]:
            L.append(f"       So far: {'; '.join(r['so_far'])}")
        if r["already_there"]:
            L.append(f"       In place already: {'; '.join(r['already_there'])}")
        if r["not_known"]:
            L.append(f"       Not known: {'; '.join(r['not_known'])}")
    return "\n".join(L or ["", "  No accounts yet."]) + "\n\n  'Qualified' means worth your time to approach. It does not mean they want to buy."
