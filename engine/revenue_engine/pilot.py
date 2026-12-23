"""The whole commercial workflow, once in every workspace, on invented companies.

  ./rev all pilot

Works on a temporary copy of the real settings; the real databases are never
opened. Each stage is a new process that knows only what the last one saved.
Real here: Sellbird's discovery, Writer, Sender and reply Handler, the approval
gate, the account book. Stand-ins: the discovery source, the mailbox and the
model's words. The network is off, so nothing could leave if something broke."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

STAGES = ("discover", "profile", "match", "prepare", "social", "approve", "follow_up", "reply", "later", "qualify", "handover", "proposal", "won", "report")
PASS, BY = "pilot only passphrase", "Kumar Natrajan"
def value(ws: str) -> int:
    """A different invented deal value for each workspace."""
    return {"esgweise": 11000, "riskweise": 22000, "training": 33000}.get(ws) or 40001 + sum(ord(c) * (n + 7) for n, c in enumerate(ws))


def check(ok, what: str) -> None:
    if not ok:
        raise AssertionError(what)
    print(f"  ok  {what}")


# ── one stage, inside one workspace ──

class Stage:
    def __init__(self):
        import socket

        from revenue_engine.core import Book
        from sellbird import extensions, paths
        from sellbird.config import load_config
        from sellbird.state import StateManager
        self.home = Path(paths.PROJECT_ROOT)
        if not (self.home.parent / ".pilot").is_file():
            raise SystemExit("the pilot runs only in its own temporary copy")

        def off(*_a, **_k):
            raise OSError("the network is off in the pilot")
        socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = off
        extensions.registry()                       # loads the add-on the normal way, gate included
        self.ws, self.state, self.book = self.home.name, StateManager(), Book(self.home)
        self.cfg = load_config()
        self.good, self.slow, self.thin = (f"{n}-{self.ws}.example.com" for n in ("harbour", "meadow", "quarry"))
        self.service = next(iter(self.book.settings["services"]))

    def name(self, domain):
        return f"{domain.split('-')[0].title()} {self.ws.title()} Example"

    def account(self, domain):
        return next(a for a in self.book.rank() if a["name"] == self.name(domain))

    async def person(self, domain, role):
        cid = self.account(domain)["company_id"]
        pid = self.book.rows("SELECT prospect_id FROM buyers WHERE company_id=? AND role=?", (cid, role))[0]["prospect_id"]
        return await self.state.get_prospect(pid)

    def settings(self, change):
        import yaml

        from revenue_engine.core import Book
        f = self.home / "revenue.yaml"; s = yaml.safe_load(f.read_text()); change(s); f.write_text(yaml.safe_dump(s, sort_keys=False))
        self.book = Book(self.home)

    async def due(self, item):
        async with self.state._connect() as db:
            await db.execute("UPDATE outbox SET send_at='2026-01-01T00:00:00', error='' WHERE id=?", (item["id"],)); await db.commit()

    async def outbox(self, status, domain=None, kind=None):
        return [i for i in await self.state.get_outbox(status=status, limit=500)
                if (domain is None or i["to_email"].endswith("@" + domain)) and (kind is None or i["kind"] == kind)]

    async def sign(self, *items):
        from revenue_engine import approval
        await approval.approve(self.book, self.state, self.cfg, [await self.state.get_outbox_item(i["id"]) for i in items], PASS)

    async def drain(self):
        from sellbird.agents.sender import Sender
        from sellbird.config import EnvConfig
        box = mailbox(); s = Sender(FakeBrain(), self.state, self.cfg, EnvConfig()); s.provider, s.send_pacing = box, False
        await s._run_native()                       # queues new follow-ups, then sends what is due
        return box.sent

    async def receive(self, who, text, ident):
        from sellbird.agents.handler import Handler
        from sellbird.config import EnvConfig
        from sellbird.integrations.mail_provider import InboundMessage
        box = mailbox(); h = Handler(FakeBrain(), self.state, self.cfg, EnvConfig()); h.provider = box
        box.inbound = [InboundMessage(provider_id=ident, from_email=who.email, subject="Re: a question", body=text)]
        await h._run_native()

    async def refused(self, what, call):
        from revenue_engine.core import Refused
        try:
            r = call()
            if asyncio.iscoroutine(r):
                await r
        except Refused as e:
            return check(True, f"refused: {what} ({str(e)[:70]})")
        check(False, f"refused: {what}")

    # stages

    async def approver(self):
        from revenue_engine import approval
        approval.create(self.home, BY, PASS)

    async def discover(self):
        from sellbird.collectors import discover as d
        stage = self

        class StandIn(d.DiscoveryProvider):
            key, label = "pilot", "Pilot stand-in"

            async def fetch(self, client, env, query):
                return [d.Business(name=stage.name(x), domain=x, website=f"https://{x}", provider="pilot", source_url=f"https://{x}/", category=query.term)
                        for x in (stage.good, stage.slow, stage.thin)] + [d.Business(name="Yelp", domain="yelp.com", provider="pilot")]
        d.PROVIDERS["pilot"] = StandIn()
        from sellbird.signals import seed_signal_catalog
        await seed_signal_catalog(self.state)
        check(await self.state.set_signal_status("NO_WEBSITE", "confirmed"), "a signal is confirmed, which Sellbird asks for before it searches")
        q = d.build_queries(self.cfg, cities=["Dubai"])[:1]
        rep = await d.run_discovery(self.state, self.cfg, "pilot", q)
        check((rep.new_companies, rep.junk) == (3, 1), f"discovery saved 3 companies for '{q[0].term}' and dropped 1 directory")
        check(self.book.rank() == [], "a discovered company is not an account until it has evidence")

    async def profile(self):
        s, today = self.book.settings, date.today().isoformat()
        found = await self.state.get_company_by_domain(self.good)
        check([c["domain"] for c in await self.book.candidates(self.state)] == sorted([self.good, self.slow, self.thin]), "the 3 found companies wait to be researched")
        roles = s["roles"]

        def ev(kind, claim, d, service=""):
            return {"kind": kind, "claim": claim, "service": service, "url": f"https://{d}/{kind}", "as_of": today, "seen_on": today}

        def acc(d, need):
            who = {"url": f"https://{d}/team", "as_of": today, "seen_on": today}
            return {"name": self.name(d), "domain": d, "country": "AE", "segment": next(iter(s["segments"])),
                    "evidence": [ev("profile", f"Operates in {self.ws} test data.", d), ev("scale", "Revenue of AED 900 million.", d, "large"),
                                 *([ev("stated_need", f"The 2025 report says {self.service} work is planned.", d, self.service)] if need else []),
                                 ev("unverified", f"RUMOUR-{self.ws}", d)],
                    "buyers": [{"first_name": "Sam", "last_name": "Rivers", "title": roles["champion"][0].title(), "email": f"sam@{d}", **who},
                               {"first_name": "Lee", "last_name": "Marsh", "title": roles["economic_buyer"][0].title(), "email": f"lee@{d}", **who}] if need else []}
        bare = acc(self.good, True); bare["buyers"][0]["url"] = ""
        await self.refused("a buyer with no source", lambda: self.book.load(self.state, [bare]))
        await self.book.load(self.state, [acc(self.good, True), acc(self.slow, True), acc(self.thin, False)])
        check(self.account(self.good)["company_id"] == found.id, "the profile was added to the company discovery found, not to a copy")
        async with self.state._connect() as db:      # what an address checker would record
            await db.execute("UPDATE prospects SET email_status='verified', email_verified=1"); await db.commit()

    async def match(self):
        top, last = self.book.rank()[0], self.book.rank()[-1]
        check(top["tier"] == "A" and len(top["why"]) >= 4 and self.service in " ".join(top["why"]), f"top account is tier A at {top['total']}/100, with its reasons")
        check(last["name"] == self.name(self.thin) and last["tier"] == "?", "an account with no evidenced need gets no tier, whatever its size")
        check(top["intent"] == "none seen", "fit is not reported as buying intent")
        check((await self.person(self.good, "champion")).first_name == "Sam" and (await self.person(self.good, "economic_buyer")).first_name == "Lee", "both buyer roles read from job titles")
        check(self.book.offer(self.account(self.good)["company_id"])["service"] == self.service, f"offer matched: {self.service}")
        check(self.book.offer(self.account(self.thin)["company_id"]) == {}, "no need, no offer")

    async def prepare(self):
        from sellbird.agents.writer import Writer
        from sellbird.config import EnvConfig

        async def write():
            b = FakeBrain(); await Writer(b, self.state, self.cfg, EnvConfig(smtp_host="x", smtp_username="x", smtp_password="x")).run(); return b
        await write()
        check(await self.state.get_outbox() == [], "nothing is written before the account is approved")
        await self.book.decide_target(self.state, self.account(self.good)["company_id"], "approved", "pilot", BY)
        await self.book.decide_target(self.state, self.account(self.slow)["company_id"], "approved", "pilot", BY)
        await self.book.decide_target(self.state, self.account(self.thin)["company_id"], "rejected", "no need found", BY)
        seen = []
        for _ in range(4):
            seen += (await write()).prompts
        text = "\n".join(seen); offer = self.book.settings["services"][self.service]["consideration"]
        check(offer in text and f"{self.service} work is planned" in text, "the message is written from this account's sourced need and matched offer")
        check("RUMOUR" not in text, "unverified notes never reach the writer")
        check(await self.drain() == [], "follow-ups are queued by Sellbird's sender; nothing leaves")
        waiting = await self.outbox("pending_review")
        check({i["to_email"] for i in waiting} >= {f"sam@{self.good}", f"sam@{self.slow}"} and not await self.outbox("pending_review", self.thin), f"{len(waiting)} emails wait for approval; none for the rejected account")
        check(len({i["step"] for i in waiting if i["to_email"] == f"sam@{self.good}"}) >= 2, "first email and follow-ups are prepared")

    async def social(self):
        from sellbird import social
        draft = lambda t: social.draft(self.state, playbook_key="buyer_question", platform="linkedin", body=t, by="agent")
        check(not (await draft("x"))["success"], "no post can be drafted until its playbook is switched on")
        await social.set_active(self.state, "buyer_question", True)
        a, b = await draft(f"One question buyers of {self.service} ask, answered."), await draft("A weaker post.")
        check(a["success"] and b["success"], "two LinkedIn posts saved in this workspace")
        check(not (await social.mark_posted(self.state, a["id"]))["success"], "an unapproved post can't be marked as posted")
        await social.approve(self.state, a["id"]); await social.skip(self.state, b["id"])
        check([(await self.state.get_social_post(x["id"]))["status"] for x in (a, b)] == ["approved", "skipped"], "one approved, one rejected; both answers saved, nothing published")

    async def approve(self):
        from revenue_engine.core import offer_text
        first = next(i for i in await self.outbox("pending_review", self.good) if i["step"] == 1 and i["to_email"].startswith("sam"))
        await self.due(first)
        async with self.state._connect() as db:
            await db.execute("UPDATE outbox SET status='approved', approved_by='you' WHERE id=?", (first["id"],)); await db.commit()
        check(await self.drain() == [], "marked approved in the database but not signed: not sent")
        await self.sign(first); await self.due(first)
        if any(q.get("first") for q in self.book.settings["open_questions"]):
            check(await self.drain() == [] and "before this is answered" in (await self.state.get_outbox_item(first["id"]))["error"], "signed, but a question that stops everything is open: not sent")
        self.settings(lambda s: s.update(open_questions=[])); await self.due(first)
        check(await self.drain() == [] and "cold contact" in (await self.state.get_outbox_item(first["id"]))["error"], "signed, but the country is on hold: not sent")
        self.settings(lambda s: s["countries"]["AE"].update(cold_contact="open")); await self.due(first)
        check(await self.drain() == [] and "founder has not approved" in (await self.state.get_outbox_item(first["id"]))["error"], "country open, offer not approved by the founder: not sent")
        self.settings(lambda s: s["services"][self.service].update(founder_approved=offer_text(s["services"][self.service]))); await self.due(first)
        check([m[0] for m in await self.drain()] == [f"sam@{self.good}"], "every approval given: sent once, to the stand-in mailbox")
        lee = [i for i in await self.outbox("pending_review", self.good) if i["to_email"].startswith("lee")]
        if lee:
            await self.state.reject_outbox_item(lee[0]["id"]); await self.due(lee[0])
            check(await self.drain() == [], "a rejected email stays unsent")
        slow = next(i for i in await self.outbox("pending_review", self.slow) if i["step"] == 1 and i["to_email"].startswith("sam"))
        await self.sign(slow); await self.due(slow)
        check(len(await self.drain()) == 1, "second account's first email sent")

    async def follow_up(self):
        nxt = next(i for i in await self.outbox("pending_review", self.good) if i["step"] == 2 and i["to_email"].startswith("sam"))
        await self.due(nxt)
        check(await self.drain() == [], "a follow-up needs its own approval")
        await self.sign(nxt); await self.due(nxt)
        check(await self.drain() == [], "approved, but too soon after the first email: it waits")
        async with self.state._connect() as db:      # four days pass
            await db.execute("UPDATE outbox SET sent_at=datetime('now','-4 days') WHERE status='sent'"); await db.commit()
        await self.due(nxt)
        check(len(await self.drain()) == 1, "no reply yet: the approved follow-up is sent")

    async def reply(self):
        sam = await self.person(self.good, "champion")
        await self.receive(sam, f"Yes, WORDS-{self.ws}: we need this before our March board. A call would help.", "in-1")
        rec = await self.state.person_record(sam.id)
        check(any(m["sender"] == "prospect" and f"WORDS-{self.ws}" in m["content"] for c in rec["conversations"] for m in c["thread"]), "the reply is saved with their words")
        check(not await self.outbox("pending_review", self.good, "sequence") and not await self.outbox("approved", self.good, "sequence"), "follow-ups to everyone at the company stopped")
        answer = await self.outbox("pending_review", self.good, "reply")
        await self.due(answer[0]) if answer else None
        check(len(answer) == 1 and await self.drain() == [], "an answer is drafted and waits for approval")
        await self.sign(answer[0]); await self.due(answer[0])
        check(len(await self.drain()) == 1, "approved answer sent")
        check(any("Is it a lead?" in x for x in await self.book.todo(self.state)), "the to-do list asks Kumar whether it is a lead")

    async def later(self):
        sam = await self.person(self.slow, "champion")
        await self.receive(sam, "Not this quarter. Please come back after the budget round.", "in-2")
        far = (date.today() + timedelta(days=90)).isoformat()
        await self.book.later(self.state, sam.id, far, "after the budget round", BY)
        check(not any("Time to go back" in x for x in await self.book.todo(self.state)), "'not now' is parked and stays quiet until its date")
        check(far in json.dumps((await self.book.summary(self.state))["accounts"]), "the report shows the date")
        await self.book.later(self.state, sam.id, date.today().isoformat(), "after the budget round", BY)
        check(any("Time to go back" in x for x in await self.book.todo(self.state)), "on the day, the to-do list brings it back")

    async def qualify(self):
        sam, lee = await self.person(self.good, "champion"), await self.person(self.good, "economic_buyer")
        q = self.book.settings["qualification"]
        await self.refused("a lead who never replied", lambda: self.book.qualify(self.state, lee.id, {x: "y" for x in q}, "qualified", BY))
        await self.refused("a lead with criteria unanswered", lambda: self.book.qualify(self.state, sam.id, {q[0]: "yes"}, "qualified", BY))
        await self.refused("a meeting before qualification", lambda: self.book.meeting(self.state, sam.id, "2027-01-12T10:00+04:00", BY))
        await self.book.qualify(self.state, sam.id, {x: "said in the reply" for x in q}, "qualified", BY)
        check(self.book.decision(sam.id, "lead")["decision"] == "qualified", f"qualified against this workspace's {len(q)} criteria")

    async def handover(self):
        sam = await self.person(self.good, "champion")
        text = await self.book.brief(self.state, sam.id)
        check(f"WORDS-{self.ws}" in text and "Lee Marsh" in text and f"{self.good}/stated_need" in text, "founder brief holds their words, the sources and the other buyer")
        when = f"{date.today() + timedelta(days=14)}T10:00+04:00"
        await self.refused("a meeting before the founder accepts", lambda: self.book.meeting(self.state, sam.id, when, BY))
        self.book.founder(sam.id, "accepted", "Tuesday works", BY)
        await self.book.meeting(self.state, sam.id, when, BY)
        check((await self.state.person_record(sam.id))["person"]["stage"] == "meeting_booked", "handed over, meeting recorded, no invitation sent")

    async def proposal(self):
        sam = await self.person(self.good, "champion")
        await self.refused("a price the founder didn't state", lambda: self.book.deal(self.state, sam.id, "proposal", 1, "", BY))
        await self.book.deal(self.state, sam.id, "proposal", value(self.ws), "chase in a week", BY, "Scope sent at this fee")
        got = await self.book.summary(self.state)
        check(got["results"]["open_value"] == value(self.ws) and "chase in a week" in got["proposals"][0], f"proposal open at {value(self.ws):,} with its next step")

    async def won(self):
        sam = await self.person(self.good, "champion")
        await self.book.deal(self.state, sam.id, "won", None, "signed", BY, "Signed today")
        check((await self.state.person_record(sam.id))["person"]["stage"] == "won", "proposal moved to won")

    async def report(self):
        got = await self.book.summary(self.state)
        check(got["results"] == {"qualified": 1, "meetings": 1, "open_value": 0, "won_value": value(self.ws)} and not got["proposals"], f"won value {value(self.ws):,} counted once")
        paid = [k for k, r in got["by_source"].items() if r["won_value"]]
        check(len(paid) == 1 and paid[0].startswith("campaign: "), "revenue is credited to the campaign that reached them")
        gates = [d["gate"] for d in self.book.rows("SELECT gate FROM decisions ORDER BY id")]
        order = [gates.index(g) for g in ("target", "approval", "email", "lead", "founder", "commercial")]
        check(order == sorted(order), "every decision is in the log, in order")
        check(any("rejected" in x for x in await self.book.history(self.state)), "rejections are in the log too")


def mailbox():
    from sellbird.integrations.mail_provider import MailProvider, SendResult

    class Mailbox(MailProvider):
        name = "smtp"

        def __init__(self): self.sent, self.inbound = [], []
        def is_configured(self): return True
        async def get_replies(self, limit=50): return self.inbound
        async def test_connection(self): return True, "stand-in"

        async def send_email(self, to_email, subject, body, thread_ref="", in_reply_to=""):
            self.sent.append((to_email, subject, body))
            return SendResult(ok=True, message_id=f"<{to_email}-{len(body)}@pilot>", thread_ref=to_email)
    return Mailbox()


class FakeBrain:
    """The model's words, canned. Everything around them is the real code."""
    paused_reason = ""

    def __init__(self): self.prompts = []
    def load_skills_for_agent(self, *_): return ""
    def load_skill(self, *_): return ""
    def load_prompt(self, *_a, **_k): return "RULES"

    async def think(self, prompt, session_id=None, agent="", task=""):
        if task == "classify_intent":
            return "objection" if "budget round" in prompt else "interested"
        return "Thanks for the reply. I will check with the founder and come back to you."

    async def think_json(self, prompt, session_id=None, agent="", task=""):
        self.prompts.append(prompt)
        if task == "personal_email":
            return {"subject": "the work in your report", "body": "Hi {{first_name}},\n\nYour 2025 report says this work is planned. The first year is the one that needs most time.\n\nShall I send the page that sets out what it asks for?".replace("{{first_name}}", "Lee" if "Lee" in prompt and "Sam" not in prompt else "Sam")}
        return [{"step": n, "subject": "the work in your report", "body": "Hi {{first_name}},\n\nOne more thought on the report at {{company}}. The first year is the one that needs most time.\n\nShall I send the page?", "delay_days": 3 * (n > 1)} for n in (1, 2, 3)]


async def one(stage: str) -> None:
    s = Stage(); await s.state.init_db(); await getattr(s, stage)()


# ── all of it ──

def leaks(spaces: Path, names: list[str]) -> list[str]:
    """Another workspace's companies, people or words in this one's databases."""
    import sqlite3
    out = []
    for w in names:
        text = ""
        for db in (spaces / w / "data").glob("*.db"):
            with sqlite3.connect(db) as c:
                text += "\n".join(c.iterdump())
        for o in names:
            hit = [m for m in (f"-{o}.example.com", f"WORDS-{o}", f"RUMOUR-{o}", f"{o.title()} Example") if m in text]
            if (o == w) != bool(hit):
                out.append(f"{w}: {'its own data is missing' if o == w else f'holds data of {o}: {hit}'}")
    return out


def main(argv: list[str]) -> int:
    import yaml
    engine, real, sb = (Path(a).resolve() for a in argv)
    names, failed = sorted(p.parent.name for p in real.glob("*/revenue.yaml")), []
    with tempfile.TemporaryDirectory(prefix="rev-pilot-") as t:
        spaces = Path(t).resolve() / "workspaces"; spaces.mkdir(); (spaces / ".pilot").write_text("")
        for w in names:
            shutil.copytree(real / w, spaces / w, ignore=shutil.ignore_patterns("data", ".env", "private.yaml", "research", "drafts"))
            (spaces / w / "data").mkdir(); (spaces / w / ".env").write_text("")
            f = spaces / w / "revenue.yaml"; s = yaml.safe_load(f.read_text())       # start closed, however far the real one has come
            for c in s["countries"].values():
                c["cold_contact"] = "hold"
            for x in s["services"].values():
                x["founder_approved"] = False
            f.write_text(yaml.safe_dump(s, sort_keys=False))

        def run(w, stages=STAGES):
            """One business, stage by stage. The three run at the same time."""
            out = [f"\n== {w}"]
            for stage in stages:
                env = {k: v for k, v in os.environ.items() if not k.startswith("REV_")}
                r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--stage", stage], capture_output=True, text=True, cwd=spaces / w, stdin=subprocess.DEVNULL, timeout=180,
                                   env={**env, "SELLBIRD_HOME": str(spaces / w), "PYTHONPATH": f"{engine}{os.pathsep}{sb}", "PYTHONDONTWRITEBYTECODE": "1"})
                out += [f" {stage}", *(x for x in r.stdout.splitlines() if x.startswith("  "))]
                if r.returncode:
                    bad = f"{w}, {stage}: {(r.stderr.strip().splitlines() or ['?'])[-1]}"
                    print(r.stderr[-1500:], file=sys.stderr)
                    return [*out, f"  FAILED  {bad}"], bad
            return out, ""
        run(names[0], ["approver"])          # one person approves for every business, so once
        with ThreadPoolExecutor() as pool:
            for out, bad in pool.map(run, names):
                print("\n".join(out))
                failed += [bad] if bad else []
        print("\n== all together")
        found = leaks(spaces, names) if not failed else ["not checked, because a stage failed"]
        failed += found if found != ["not checked, because a stage failed"] else []
        print("  ok  no workspace holds another's companies, people or words" if not found else f"  FAILED  {found}")
        r = subprocess.run([str(engine / "rev"), "all", "report"], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(spaces), "SELLBIRD_REPO": str(sb)})
        good = r.returncode == 0 and all(f"{value(w):,} AED" in r.stdout for w in names)
        print(f"  {'ok ' if good else 'FAILED'} one report shows each workspace's own revenue")
        failed += [] if good else ["report: " + (r.stderr.strip() or "a value is missing")]
        print("\n".join(r.stdout.split("## Accounts")[0].splitlines()[2:]))
    print("PILOT PASSED on invented data, with a stand-in mailbox. Nothing was sent." if not failed else f"PILOT FAILED: {len(failed)} problem(s)\n" + "\n".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--stage"]:
        asyncio.run(one(sys.argv[2]))
    else:
        raise SystemExit(main(sys.argv[1:]))
