"""The whole workflow on invented companies (example.com). No network, no real
mailbox, no model: a fake mailbox and canned text stand in for them."""
import asyncio
import os
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from revenue_engine import approval, plugin
from revenue_engine.core import Book, Refused, offer_text
from sellbird import extensions
from sellbird.config import EnvConfig, load_config
from sellbird.integrations.mail_provider import InboundMessage, MailProvider, SendResult
from sellbird.state import StateManager

ROOT = Path(__file__).resolve().parents[2]
WS = ROOT / "workspaces" / "esgweise"
TODAY = date.today().isoformat()
BY = "Kumar Natrajan"


def copy_of(f, name):
    """ESGweise's settings as the settings of a workspace called `name`."""
    return (WS / f).read_text().replace("slug: esgweise", f"slug: {name}")


class Mailbox(MailProvider):
    name = "smtp"

    def __init__(self):
        self.sent, self.inbound = [], []

    def is_configured(self):
        return True

    async def send_email(self, to_email, subject, body, thread_ref="", in_reply_to=""):
        self.sent.append((to_email, subject, body))
        return SendResult(ok=True, message_id=f"<m{len(self.sent)}@x>", thread_ref=f"t{len(self.sent)}")

    async def get_replies(self, limit=50):
        return self.inbound

    async def test_connection(self):
        return True, "fake"


class Brain:
    paused_reason = ""

    def __init__(self):
        self.prompts = []

    def load_skills_for_agent(self, *_): return ""
    def load_skill(self, *_): return ""
    def load_prompt(self, *_a, **_k): return "RULES"

    async def think(self, prompt, session_id=None, agent="", task=""):
        return "interested" if task == "classify_intent" else "Thanks, Sam. I will check with the founder and come back with times."

    async def think_json(self, prompt, session_id=None, agent="", task=""):
        self.prompts.append(prompt)
        if task == "personal_email":
            return {"subject": "climate section", "body": "Hi Sam,\n\nYour 2025 report has no climate section, and the new rule asks for one this year.\n\nShall I send the page that sets out what it asks for?"}
        return [{"step": n, "subject": "climate section", "body": "Hi {{first_name}},\n\nOne more thought on the report at {{company}}. The first year is the one that needs most time.\n\nShall I send the page?", "delay_days": 3 * (n > 1)} for n in (1, 2, 3)]


CLIMATE, GHG = "financed emissions and climate risk", "greenhouse gas inventory and evidence file"


def ev(kind, claim, domain, service="", as_of=TODAY, host=None):
    return {"kind": kind, "claim": claim, "service": service, "url": f"https://{host or domain}/{kind}", "as_of": as_of, "seen_on": TODAY}


def account(name="Northwind Example PJSC", domain="northwind.example.com", country="AE", **kw):
    who = {"url": f"https://{domain}/team", "seen_on": TODAY, "as_of": TODAY}
    return {"name": name, "domain": domain, "country": country, "segment": "Listed company", "evidence": [
        ev("profile", "Runs toll roads.", domain),
        ev("stated_need", "The 2025 report says a climate risk plan is under way.", domain, CLIMATE),
        ev("scale", "Revenue of AED 900 million.", domain, "large"),
        ev("context", "PRIVATE-NOTE for Kumar only.", domain)],
        "buyers": [
            {"first_name": "Sam", "last_name": "Rivers", "title": "Head of Sustainability", "email": f"sam@{domain}", **who},
            {"first_name": "Lee", "last_name": "Marsh", "title": "Chief Financial Officer", **who}], **kw}


@pytest.fixture
def env(tmp_path, monkeypatch):
    tmp_path = tmp_path / "esgweise"; tmp_path.mkdir()      # alone in its folder: no sister workspaces
    for f in ("revenue.yaml", "sellbird.yaml"):
        (tmp_path / f).write_text((WS / f).read_text())
    monkeypatch.setattr(plugin, "home", lambda: tmp_path)
    plugin.install(extensions.reset_for_tests())
    state = StateManager(str(tmp_path / "data" / "sellbird.db"))
    (tmp_path / "data").mkdir()
    asyncio.run(state.init_db())
    return tmp_path, Book(tmp_path), state


PASS = "correct horse battery"


async def sign(home, state, *ids, phrase=PASS):
    """What `./rev <workspace> approve` does after Kumar types the passphrase."""
    if not approval.approver(home):
        approval.create(home, BY, PASS)
    cfg = load_config(str(home / "sellbird.yaml"))
    return await approval.approve(Book(home), state, cfg, [await state.get_outbox_item(i) for i in ids], phrase)


def sender(home, state, box):
    from sellbird.agents.sender import Sender
    s = Sender(Brain(), state, load_config(str(home / "sellbird.yaml")), EnvConfig())
    s.provider, s.send_pacing = box, False
    return s


def clear(home, country=True, offer=True, code="AE"):
    """What legal advice and the founder would clear; only ever in a test home."""
    s = yaml.safe_load((home / "revenue.yaml").read_text())
    if country:
        s["countries"][code]["cold_contact"] = "open"
    s["open_questions"] = []
    for svc in s["services"].values():
        svc["founder_approved"] = offer_text(svc) if offer else False
    (home / "revenue.yaml").write_text(yaml.safe_dump(s))
    return Book(home)


async def verify(state, email):
    async with state._connect() as db:
        await db.execute("UPDATE prospects SET email_status='verified', email_verified=1 WHERE email=?", (email,))
        await db.commit()


async def write_campaign(home, state):
    from sellbird.agents.writer import Writer
    brain = Brain()
    w = Writer(brain, state, load_config(str(home / "sellbird.yaml")), EnvConfig(smtp_host="x", smtp_username="x", smtp_password="x"))
    await w.run()
    return brain


def test_whole_workflow_from_target_to_revenue(env):
    home, book, state = env

    async def go():
        await book.load(state, [account(), account("Quiet Example PJSC", "quiet.example.com", buyers=[])])
        ranked = book.rank()
        assert [r["name"] for r in ranked] == ["Northwind Example PJSC", "Quiet Example PJSC"]
        assert ranked[0]["parts"] == {"segment": 20, "country": 14, "need": 45, "scale": 20} and ranked[0]["tier"] == "A"
        assert ranked[0]["intent"] == "none seen" and "missing evaluator" in ranked[0]["buyers"]
        cid = ranked[0]["company_id"]
        await verify(state, "sam@northwind.example.com")

        # Nothing is written until Kumar approves the account.
        await write_campaign(home, state)
        assert await state.get_outbox() == []
        await book.decide_target(state, cid, "approved", "clear gap", BY)
        brain = await write_campaign(home, state)
        assert any("climate risk plan is under way" in p and "Offer to make in this email: a short written review" in p for p in brain.prompts)
        assert not any("PRIVATE-NOTE" in p for p in brain.prompts)
        pending = await state.get_outbox(status="pending_review")
        assert pending and pending[0]["to_email"] == "sam@northwind.example.com"

        # Not approved: nothing leaves.
        box = Mailbox(); s = sender(home, state, box)
        await s._drain_due(); assert box.sent == []
        # Email approved, country still on hold: held, not sent.
        await sign(home, state, pending[0]["id"])
        await s._drain_due(); assert box.sent == []
        held = await state.get_outbox(status="approved")
        assert "cold contact in United Arab Emirates is hold" in held[0]["error"]
        # Country cleared, offer not approved by the founder: still held.
        clear(home, offer=False)
        await s._drain_due(); assert box.sent == []
        assert "founder has not approved the offer" in (await state.get_outbox(status="approved"))[0]["error"]
        nonlocal_book = clear(home)
        await s._drain_due(); assert len(box.sent) == 1

        # Their reply: follow-ups stop, an answer waits for approval.
        from sellbird.agents.handler import Handler
        h = Handler(Brain(), state, load_config(str(home / "sellbird.yaml")), EnvConfig())
        h.provider = box
        box.inbound = [InboundMessage(provider_id="r1", from_email="sam@northwind.example.com", subject="Re: climate section",
                                      body="Yes, our board meets in March and we need help with this. A call would be useful.")]
        assert await h._run_native()
        pid = pending[0]["prospect_id"]
        assert (await state.get_prospect(pid)).status == "replied"
        replies = [i for i in await state.get_outbox(status="pending_review") if i["kind"] == "reply"]
        assert len(replies) == 1 and len(box.sent) == 1

        # Kumar's gate, then the founder's, in that order.
        b, crit = nonlocal_book, nonlocal_book.settings["qualification"]
        with pytest.raises(Refused, match="qualify the lead first"):
            await b.meeting(state, pid, "2027-01-12T10:00+04:00", BY)
        with pytest.raises(Refused, match="not answered"):
            await b.qualify(state, pid, {crit[0]: "yes"}, "qualified", BY)
        await b.qualify(state, pid, {q: "stated in the reply" for q in crit}, "qualified", BY)
        with pytest.raises(Refused, match="founder has not accepted"):
            await b.meeting(state, pid, "2027-01-12T10:00+04:00", BY)
        text = await b.brief(state, pid)
        assert "board meets in March" in text and "Lee Marsh" in text and "northwind.example.com/stated_need" in text
        b.founder(pid, "accepted", "Tuesday 10:00 works", BY)
        with pytest.raises(Refused, match="no meeting"):
            await b.deal(state, pid, "proposal", 1, "", BY, "scope agreed")
        with pytest.raises(Refused, match="time zone"):
            await b.meeting(state, pid, "2027-01-12T10:00", BY)
        await b.meeting(state, pid, "2027-01-12T10:00+04:00", BY)
        with pytest.raises(Refused, match="founder's"):
            await b.deal(state, pid, "proposal", 1000, "scope sent", BY)
        await b.deal(state, pid, "proposal", 1000, "scope sent", BY, "I sent scope at 1000")
        row = list((await b.report(state)).values())[0]
        assert row["open_value"] == 1000 and row["won"] == 0
        await b.deal(state, pid, "won", None, "signed", BY, "Signed today")
        rep = await b.report(state)
        assert len(rep) == 1
        key, row = next(iter(rep.items()))
        assert key.startswith("campaign: ")
        assert row == dict(reached=1, replied=1, qualified=1, founder_accepted=1, meetings=1, open_value=0, won=1, won_value=1000)
        # Each step left its own line, in order, with who decided it.
        assert [(d["gate"], d["decision"]) for d in b.rows("SELECT * FROM decisions ORDER BY id")] == [
            ("target", "approved"), ("approval", "approved"), ("email", "released"), ("lead", "qualified"), ("founder", "accepted"),
            ("meeting", "booked"), ("commercial", "proposal"), ("commercial", "won")]
        assert all(d["decided_by"] == BY for d in b.rows("SELECT * FROM decisions"))
        assert any("outbox: sent, sam@northwind.example.com" in line for line in await b.history(state))
    asyncio.run(go())


def test_an_account_without_evidence_is_refused_and_nothing_is_stored(env):
    _, book, state = env
    bad = account("Bad Example", "bad.example.com"); bad["evidence"][1]["url"] = "someone told me"
    noeb = account("NoTitle", "nt.example.com"); noeb["buyers"][0]["title"] = "Wizard"
    for a in (bad, noeb, account(country="ZZ"), account(evidence=[]),
              account(evidence=[ev("stated_need", "x", "a.example.com", "a service nobody sells")]),
              account(evidence=[{**ev("profile", "x", "a.example.com"), "as_of": None}])):
        with pytest.raises(Refused):
            asyncio.run(book.load(state, [account(), a]))
    assert book.rank() == [] and asyncio.run(state.count_by_stage_and_source())["stages"]["new"] == 0


def test_loading_twice_keeps_one_of_each_and_never_marks_an_address_deliverable(env):
    _, book, state = env

    async def go():
        await book.load(state, [account()])
        cid = book.rank()[0]["company_id"]
        await book.decide_target(state, cid, "approved", "fits", BY)
        assert (await book.load(state, [account()]))["new_people"] == 0
        assert book.rank()[0]["target"] == "approved" and len(book.rows("SELECT * FROM evidence")) == 4
        people = await state.get_contacts_for_company(cid)
        assert len(people) == 2 and {p.email_status for p in people} == {"guess", ""}
    asyncio.run(go())


def test_the_gate_holds_when_it_cannot_decide(env):
    home, book, state = env
    from sellbird.send_hooks import SendCheck, first_verdict
    rules = extensions.registry().send_rules

    class P: company_id = "unknown"
    check = SendCheck(item={"kind": "sequence", "approved_by": "you"}, prospect=P, config=None, state=state)
    assert "has not approved this email" in asyncio.run(first_verdict(rules, check))[1]
    assert book.cold_verdict("unknown") == "not a target account in this workspace"
    (home / "revenue.yaml").write_text("broken: [")
    assert asyncio.run(first_verdict(rules, check))[0] == "approved"      # held, i.e. not sent


def test_title_roles(env):
    _, book, _ = env
    for title, role in {"Chief Risk Officer": "evaluator", "Group CFO": "economic_buyer", "Head of Investor Relations": "champion",
                        "Head of Risk": "evaluator", "Gardener": ""}.items():
        assert book.role_for(title) == role, title


def test_what_is_missing_old_or_unverified_earns_nothing(env):
    _, book, state = env
    d = "x.example.com"
    old = (date.today() - timedelta(days=500)).isoformat()

    def one(*evidence):
        asyncio.run(book.load(state, [account("X", d, evidence=[ev("profile", "p", d), *evidence])]))
        return book.rank()[0]
    full = one(ev("stated_need", "n", d, CLIMATE), ev("scale", "s", d, "large"))
    assert full["total"] == 99
    bare = one()
    assert bare["tier"] == "?" and bare["parts"]["need"] == bare["parts"]["scale"] == 0
    assert one(ev("unverified", "maybe", d))["tier"] == "?" and "maybe" in book.rank()[0]["unverified"]
    assert one(ev("stated_need", "n", d, CLIMATE, as_of=old))["tier"] == "?"       # read today, but speaks for long ago
    assert one(ev("observed_gap", "n", d, CLIMATE))["parts"]["need"] == 18         # inferred, not said
    assert one(ev("stated_need", "n", d, CLIMATE, host="blog.example.org"))["parts"]["need"] == 22   # second-hand
    assert one(ev("stated_need", "n", "x", GHG, host=d), ev("assurer", "a", d))["parts"]["need"] == 14  # readiness mostly done
    # Big and listed is not enough: the tier needs a need. Inferred: B at most. Mostly met already: C.
    assert one(ev("observed_gap", "n", d, CLIMATE), ev("scale", "s", d, "large"))["tier"] == "B"
    assert one(ev("stated_need", "n", "x", GHG, host=d), ev("assurer", "a", d), ev("scale", "s", d, "large"))["tier"] == "C"
    assert one(ev("stated_need", "n", d, CLIMATE), ev("intent", "Tender for climate risk", d))["intent"] == "Tender for climate risk"
    assert book.rank()[0]["total"] == 79                                           # intent is shown, never added to fit


async def force(state, outbox_id, **fields):
    """Someone writing straight into Sellbird's database."""
    fields = {"status": "approved", "approved_by": "you", "send_at": "2026-01-01T00:00:00", **fields}
    async with state._connect() as db:
        await db.execute(f"UPDATE outbox SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), outbox_id))
        await db.commit()


async def rule_for(home, state, item, prospect=None):
    from sellbird.send_hooks import SendCheck, first_verdict
    return await first_verdict(extensions.registry().send_rules, SendCheck(
        item=item, prospect=prospect or await state.get_prospect(item["prospect_id"]), config=load_config(str(home / "sellbird.yaml")), state=state))


def rule(state, prospect, signed=True, **item):
    """The send gate's answer for a new email to this person, signed or not."""
    home = plugin.home()

    async def go():
        oid = await state.add_outbox_item(prospect_id=prospect.id, to_email=prospect.email, subject="s", body="b", send_at="2026-01-01T00:00:00",
                                          campaign_id=os.urandom(4).hex(), **item)
        if signed:
            await sign(home, state, oid)
        return await rule_for(home, state, await state.get_outbox_item(oid), prospect)
    return asyncio.run(go())


def test_every_approval_is_needed_and_none_stands_in_for_another(env):
    home, book, state = env
    asyncio.run(book.load(state, [account()]))
    cid = book.rank()[0]["company_id"]
    sam = next(p for p in asyncio.run(state.get_contacts_for_company(cid)) if p.first_name == "Sam")
    book = clear(home)
    assert "has not approved Northwind" in rule(state, sam)[1]
    asyncio.run(book.decide_target(state, cid, "approved", "fits", BY))
    assert rule(state, sam) is None
    assert "not approved this email" in rule(state, sam, signed=False, status="approved", approved_by="autopilot")[1]
    assert "not approved this email" in rule(state, sam, signed=False, status="approved", approved_by="autopilot", kind="reply")[1]
    # An account approval is not a lead, a meeting or a deal.
    for step in (book.meeting(state, sam.id, "2027-01-12T10:00+04:00", BY), book.deal(state, sam.id, "won", 5, "", BY, "yes")):
        with pytest.raises(Refused):
            asyncio.run(step)
    # A buyer whose job was last seen long ago is held.
    stale = account(); stale["buyers"][0]["as_of"] = (date.today() - timedelta(days=200)).isoformat()
    asyncio.run(book.load(state, [stale]))
    assert "not confirmed as current" in rule(state, sam)[1]
    # Someone no longer on the account is held, and the Writer skips them.
    gone = account(); gone["buyers"] = gone["buyers"][1:]
    asyncio.run(book.load(state, [gone]))
    assert "not confirmed as current" in rule(state, sam)[1] and asyncio.run(state.get_prospect(sam.id)).score == 0
    # Rejection cancels for good, even an email already approved.
    asyncio.run(book.load(state, [account()]))
    asyncio.run(book.decide_target(state, cid, "rejected", "too small", BY))
    assert rule(state, sam)[0] == "cancelled"
    assert [d["decision"] for d in book.rows("SELECT * FROM decisions WHERE gate='target'")] == ["approved", "rejected"]


def test_a_rejected_email_never_goes(env):
    home, book, state = env

    async def go():
        await book.load(state, [account()])
        await verify(state, "sam@northwind.example.com")
        b = clear(home)
        await b.decide_target(state, b.rank()[0]["company_id"], "approved", "fits", BY)
        await write_campaign(home, state)
        item = (await state.get_outbox(status="pending_review"))[0]
        await sign(home, state, item["id"])
        await state.reject_outbox_item(item["id"])          # the dashboard's and Sellbird's own way
        with pytest.raises(Refused, match="rejected email"):
            await sign(home, state, item["id"])
        await force(state, item["id"])                      # and the status put back by hand
        assert (await rule_for(home, state, await state.get_outbox_item(item["id"])))[0] == "cancelled"
        box = Mailbox(); await sender(home, state, box)._drain_due()
        assert box.sent == []
    asyncio.run(go())


@pytest.fixture(params=["esgweise", "riskweise", "training"])
def real(request, tmp_path, monkeypatch):
    """A copy of each real configuration with an invented, fully cleared account."""
    home = tmp_path / request.param; (home / "data").mkdir(parents=True)
    for f in ("revenue.yaml", "sellbird.yaml"):
        (home / f).write_text((ROOT / "workspaces" / request.param / f).read_text())
    monkeypatch.setattr(plugin, "home", lambda: home)
    plugin.install(extensions.reset_for_tests())
    state = StateManager(str(home / "data" / "sellbird.db")); asyncio.run(state.init_db())
    book = clear(home); s = book.settings
    d = "northwind.example.com"
    a = account(segment=next(iter(s["segments"])), evidence=[ev("stated_need", "n", d, next(iter(s["services"])))])
    for b in a["buyers"]:
        b["role"] = "champion"

    async def go():
        await book.load(state, [a])
        cid = book.rank()[0]["company_id"]
        await book.decide_target(state, cid, "approved", "fits", BY)
        await verify(state, f"sam@{d}")
        sam = next(p for p in await state.get_contacts_for_company(cid) if p.first_name == "Sam")
        oid = await state.add_outbox_item(prospect_id=sam.id, to_email=sam.email, subject="climate section", body="Hi Sam,\n\nShall I send the page?",
                                          send_at="2026-01-01T00:00:00", kind="reply", status="pending_review")
        return sam, oid
    sam, oid = asyncio.run(go())
    return home, book, state, sam, oid


def test_only_a_signed_approval_of_this_exact_email_sends(real):
    home, book, state, sam, oid = real
    from sellbird import dashboard

    async def go():
        box = Mailbox(); s = sender(home, state, box)

        async def held(word):
            await s._drain_due()
            item = await state.get_outbox_item(oid)
            assert box.sent == [] and word in item["error"], item
        # The database says approved, by "you". Nobody signed it.
        await force(state, oid); await held("has not approved this email")
        # Every other way to approve is refused and written down.
        await force(state, oid, status="pending_review", approved_by="", error="")
        dashboard._state, was = (lambda: state), dashboard._state
        try:
            for call in (dashboard.outbox_approve(oid), dashboard.outbox_approve_all()):
                r = await call
                assert r.status_code == 500 and b"approve" in r.body and b"success\":true" not in r.body
        finally:
            dashboard._state = was
        for one in (oid, None):
            with pytest.raises(Refused):
                await state.approve_outbox(one)
        with pytest.raises(Refused, match="wrong passphrase"):
            approval.create(home, BY, PASS); await sign(home, state, oid, phrase="let me in please")
        assert (await state.get_outbox_item(oid))["status"] == "pending_review"
        # An approval row written by hand, with a made-up signature.
        book.log(sam.id, "approval", "approved", {"outbox_id": oid, "at": "2026-01-01T00:00:00", "signature": "AAAA"}, BY)
        await force(state, oid); await held("not genuine")
        # A real approval, but the email was changed afterwards.
        good = await state.get_outbox_item(oid)
        await sign(home, state, oid)
        for change in ({"body": "Hi Sam,\n\nIt costs 5000."}, {"subject": "other"}, {"kind": "sequence"}):
            await force(state, oid, **change); await held("not the email")
            await force(state, oid, **{k: good[k] for k in change})
        # Sellbird's own check stops a changed recipient first; so does ours.
        assert "not the email" in (await rule_for(home, state, {**good, "to_email": "lee@northwind.example.com"}))[1]
        # A real approval copied onto a second, identical email.
        other = await state.add_outbox_item(prospect_id=sam.id, to_email=sam.email, subject=good["subject"], body=good["body"], send_at="2026-01-01T00:00:00", kind="reply", campaign_id="second")
        d = book.decision(sam.id, "approval")
        book.log(sam.id, "approval", "approved", {**d["detail"], "outbox_id": other}, BY)
        assert "not genuine" in (await rule_for(home, state, await state.get_outbox_item(other)))[1]
        # The approved email itself still goes, later and from a fresh start, once.
        await force(state, oid, error="")
        await sender(home, StateManager(state.db_path), box)._drain_due()
        assert [m[0] for m in box.sent] == [sam.email]
        await force(state, oid, sent_at=None, message_id=""); await s._drain_due()
        assert len(box.sent) == 1 and "already used" in (await state.get_outbox_item(oid))["error"]
        log = [(d["gate"], d["decision"], d["decided_by"]) for d in book.rows("SELECT * FROM decisions WHERE gate IN ('approval','email') ORDER BY id")]
        assert log[:5] == [("approval", "refused", "dashboard or command")] * 4 + [("approval", "refused", "unknown")]
        assert ("approval", "approved", BY) in log and log[-1] == ("email", "released", BY)
        assert not any("signature" in line for line in await book.history(state))
        # Approving an email opened nothing else.
        for step in (book.meeting(state, sam.id, "2027-01-12T10:00+04:00", BY), book.deal(state, sam.id, "proposal", 5, "", BY, "yes")):
            with pytest.raises(Refused):
                await step
    asyncio.run(go())


def test_a_revoked_approval_never_sends(real):
    home, book, state, sam, oid = real

    async def go():
        await sign(home, state, oid)
        assert await rule_for(home, state, await state.get_outbox_item(oid)) is None
        assert await approval.reject(book, state, oid, BY) == 1
        await force(state, oid)
        box = Mailbox(); await sender(home, state, box)._drain_due()
        assert box.sent == [] and (await state.get_outbox_item(oid))["status"] == "cancelled"
        assert "signature" not in book.rows("SELECT * FROM decisions WHERE gate='approval' AND decision='approved'")[0]["detail"]
        assert book.decision(sam.id, "approval")["decision"] == "rejected"
        # A different approver's key opens nothing.
        (home.parent / "approver.json").unlink(); approval.create(home, "Someone Else", PASS)
        new = await state.add_outbox_item(prospect_id=sam.id, to_email=sam.email, subject="x", body="b", send_at="2026-01-01T00:00:00", kind="reply", step=3)
        with pytest.raises(Refused, match="the approver is Someone Else"):
            await sign(home, state, new)
        with pytest.raises(Refused, match="already exists"):
            approval.create(home, BY, PASS)
    asyncio.run(go())


def test_texts_and_instantly_cannot_send_from_a_workspace(env):
    from sellbird.integrations.instantly import InstantlyClient
    from sellbird.integrations.twilio import TwilioClient, TwilioError
    with pytest.raises(TwilioError, match="off in this workspace"):
        asyncio.run(TwilioClient("a", "b", from_number="+15550100").send("+15550101", "hi"))
    for name in ("create_campaign", "activate_campaign", "add_leads", "send_reply"):
        with pytest.raises(Refused, match="off in this workspace"):
            asyncio.run(getattr(InstantlyClient, name)(None))


def test_an_introduction_leads_to_an_opportunity_without_any_email(env):
    home, book, state = env

    async def go():
        await book.load(state, [account()])
        cid = book.rank()[0]["company_id"]
        lee = next(p for p in await state.get_contacts_for_company(cid) if p.first_name == "Lee")
        crit = {q: "said on the call" for q in book.settings["qualification"]}

        async def step(status, via="", outcome="", follow="", b=book):
            return await b.intro(state, lee.id, status, via, outcome, follow, BY)
        with pytest.raises(Refused, match="who could introduce"):
            await step("to_ask")
        await step("to_ask", "Dana Example")
        assert any("Introduction to Lee Marsh via Dana Example" in line for line in await book.todo(state))
        with pytest.raises(Refused, match="has not approved Northwind"):
            await step("asked", follow="2099-01-01")
        await book.decide_target(state, cid, "approved", "fits", BY)
        for bad in (dict(status="asked"), dict(status="asked", follow="soon"), dict(status="introduced")):
            with pytest.raises(Refused):
                await step(**bad)
        await step("asked", follow="2099-01-01")
        assert not any("Lee Marsh" in line for line in await book.todo(state))        # not due yet
        with pytest.raises(Refused, match="haven't replied"):
            await book.qualify(state, lee.id, crit, "qualified", BY)
        await step("introduced", outcome="Lee: we need help before the March board")
        assert "no qualified opportunity yet" in (await book.intros(state))[0]
        assert any("Lee Marsh was introduced" in line for line in await book.todo(state))
        await book.qualify(state, lee.id, crit, "qualified", BY)
        assert "Via Dana Example: introduced. Lee: we need help" in await book.brief(state, lee.id)
        with pytest.raises(Refused, match="founder has not accepted"):
            await book.meeting(state, lee.id, "2027-01-12T10:00+04:00", BY)
        book.founder(lee.id, "accepted", "Tuesday", BY)
        await book.meeting(state, lee.id, "2027-01-12T10:00+04:00", BY)
        await book.deal(state, lee.id, "proposal", 1000, "", BY, "scope at 1000")
        line = (await book.intros(state))[0]
        assert all(w in line for w in ("ESGweise", "Northwind", "Lee Marsh", "Dana Example", "introduced", "proposal, 1000"))
        assert (await book.report(state))["introduction: via Dana Example"]["open_value"] == 1000
        assert await state.get_outbox() == []
    asyncio.run(go())


def test_one_opt_out_counts_in_every_workspace_and_two_never_chase_one_company(tmp_path, monkeypatch):
    books = {}
    for n in ("one", "two"):
        (tmp_path / n / "data").mkdir(parents=True)
        for f in ("revenue.yaml", "sellbird.yaml"):
            (tmp_path / n / f).write_text(copy_of(f, n))
        st = StateManager(str(tmp_path / n / "data" / "sellbird.db")); asyncio.run(st.init_db())
        books[n] = (Book(tmp_path / n), st)
    book, state = books["one"]
    assert book.elsewhere("sam@northwind.example.com") == ("", "")
    asyncio.run(books["two"][1].add_outbox_item(prospect_id="p", to_email="lee@northwind.example.com", subject="s", body="b",
                                                send_at="2026-01-01", status="sent"))
    with sqlite3.connect(tmp_path / "two/data/sellbird.db") as c:
        c.execute("UPDATE outbox SET sent_at = datetime('now', '-5 days')")
    assert book.elsewhere("sam@northwind.example.com")[0] == "wait"
    assert book.elsewhere("sam@other.example.com") == ("", "")
    asyncio.run(books["two"][1].add_suppression("address", "sam@northwind.example.com", reason="opted_out"))
    assert book.elsewhere("Sam@Northwind.example.com")[0] == "stop"
    # And the send gate acts on it, with everything else cleared.
    monkeypatch.setattr(plugin, "home", lambda: tmp_path / "one")
    plugin.install(extensions.reset_for_tests())
    asyncio.run(book.load(state, [account()]))
    clear(tmp_path / "one")
    cid = book.rank()[0]["company_id"]
    asyncio.run(book.decide_target(state, cid, "approved", "fits", BY))
    sam = next(p for p in asyncio.run(state.get_contacts_for_company(cid)) if p.first_name == "Sam")
    assert rule(state, sam) == ("cancelled", "revenue.target: they asked two not to write again")


def test_an_opted_out_person_cannot_be_qualified(env):
    _, book, state = env

    async def go():
        await book.load(state, [account()])
        p = (await state.get_contacts_for_company(book.rank()[0]["company_id"]))[0]
        await state.update_prospect_status(p.id, "opted_out")
        with pytest.raises(Refused, match="opted out"):
            await book.qualify(state, p.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)
    asyncio.run(go())


def rev(spaces, *args):
    return subprocess.run([str(ROOT / "engine" / "rev"), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "REV_WORKSPACES": str(spaces), "SELLBIRD_REPO": os.environ.get("SELLBIRD_REPO", str(Path.home() / "sellbird"))})


def test_two_workspaces_share_the_tool_and_nothing_else(tmp_path):
    for n in ("one", "two"):
        (tmp_path / n).mkdir()
        for f in ("revenue.yaml", "sellbird.yaml"):
            (tmp_path / n / f).write_text(copy_of(f, n).replace("workspace: ESGweise", f"workspace: {n}"))
        r = rev(tmp_path, n, "init"); assert r.returncode == 0, r.stderr
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([account()]))
    assert rev(tmp_path, "one", "load", str(tmp_path / "a.yaml")).returncode == 0
    assert "Northwind" in rev(tmp_path, "one", "rank").stdout
    assert "Northwind" not in rev(tmp_path, "two", "rank").stdout
    # An agent or a script can't make Kumar's decisions.
    r = rev(tmp_path, "one", "target", "Northwind", "approved", "--reason", "x")
    assert r.returncode == 1 and "decision: run it yourself" in r.stderr
    assert "SENDING PAUSED" in rev(tmp_path, "one", "outbox").stdout


SB = Path(os.environ.get("SELLBIRD_REPO", str(Path.home() / "sellbird")))


def start(home, code, **extra):
    """A plain Python in this workspace, as Sellbird's own child processes start."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("SMTP", "IMAP"))}
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=home,
                          env={**clean, "SELLBIRD_HOME": str(home), "PYTHONPATH": f"{ROOT / 'engine'}:{SB}", **extra})


@pytest.fixture
def spaces(tmp_path):
    for n in ("one", "two"):
        (tmp_path / n / "data").mkdir(parents=True)
        for f in ("revenue.yaml", "sellbird.yaml"):
            (tmp_path / n / f).write_text(copy_of(f, n).replace('name: "ESGweise"', f'name: "Brand {n}"'))
        (tmp_path / n / "skills").mkdir()
        (tmp_path / n / "skills" / "product_knowledge.md").write_text(f"KNOWLEDGE-{n}")
    (tmp_path / "one" / ".env").write_text("SMTP_HOST=mail.one.example.com\nSMTP_PASSWORD=marker-one\n")
    (tmp_path / "two" / ".env").write_text("")
    return tmp_path


def test_keys_config_skills_database_and_saved_passwords_stay_in_their_workspace(spaces):
    # The heartbeat's own module, imported first: the path that used to read the main folder's keys.
    code = ("import sellbird.main as m; from sellbird import state, secrets; from sellbird.brain import _read_knowledge;"
            "from sellbird.config import load_config; e = m.load_env();"
            "print(e.smtp_host, '|', e.smtp_password, '|', e.imap_host, '|', load_config().product.name, '|', state.DB_PATH, '|',"
            "_read_knowledge('skills', 'product_knowledge'), '|', secrets.SERVICE)")
    # Keys left in the shell by another business must not get in.
    shell = {"SMTP_HOST": "shell.example.com", "IMAP_HOST": "shell.example.com", "SMTP_PASSWORD": "marker-shell"}
    for n, host, pw in (("one", "mail.one.example.com", "marker-one"), ("two", "", "")):
        r = start(spaces / n, code, **shell)
        got = [x.strip() for x in r.stdout.strip().split("|")]
        assert got == [host, pw, "", f"Brand {n}", str((spaces / n / "data" / "sellbird.db").resolve()), f"KNOWLEDGE-{n}", f"sellbird-{n}"], r.stderr


def test_the_main_folders_mailbox_is_never_used(spaces):
    main = spaces / "main"; main.mkdir()
    (main / "sellbird").symlink_to(SB / "sellbird")
    (main / ".env").write_text("SMTP_HOST=main-folder.example.com\nIMAP_HOST=main-folder.example.com\n")
    # A real script file: with `python -c`, dotenv looks in the current folder and would prove nothing.
    (main / "go.py").write_text("import sellbird.main as m; e = m.load_env(); print(e.smtp_host, '|', e.imap_host)\n")
    r = subprocess.run([sys.executable, str(main / "go.py")], capture_output=True, text=True, cwd=main,
                       env={**{k: v for k, v in os.environ.items() if not k.startswith(("SMTP", "IMAP"))},
                            "SELLBIRD_HOME": str(spaces / "one"), "PYTHONPATH": f"{ROOT / 'engine'}:{main}"})
    assert r.stdout.strip() == "mail.one.example.com |", r.stdout + r.stderr


def test_every_key_sellbird_can_read_is_covered():
    """Fails after a Sellbird upgrade that adds a key we don't isolate yet."""
    import re
    from revenue_engine.isolate import KEY_PREFIXES
    names = {n.upper() for n in EnvConfig.model_fields} | set(re.findall(r"^#? ?([A-Z][A-Z0-9_]+)=", (SB / ".env.example").read_text(), re.M))
    assert [n for n in names if not n.startswith(KEY_PREFIXES)] == []


def test_starting_without_rev_stops_instead_of_running_unguarded(spaces):
    home = spaces / "one"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    code = "from sellbird.config import load_config; load_config()"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=home, env={**env, "SELLBIRD_HOME": str(home), "PYTHONPATH": str(SB)})
    assert r.returncode != 0 and "start-this-workspace-with-rev" in r.stderr
    # The heartbeat itself, with a mailbox set: it can't read the config, so it never starts.
    for args in (["-m", "sellbird.main"], ["-m", "sellbird", "run"]):
        r = subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=home, timeout=30, stdin=subprocess.DEVNULL,
                           env={**env, "SELLBIRD_HOME": str(home), "PYTHONPATH": str(SB)})
        assert r.returncode != 0, r.stdout
    # Sellbird saving the file keeps the mark; a file without it doesn't start at all.
    code = ("import yaml; p='sellbird.yaml'; d=yaml.safe_load(open(p)); d['product']['name']='Saved';"
            "open(p,'w').write(yaml.safe_dump(d, sort_keys=False)); print(yaml.safe_load(open(p))['product']['name'])")
    assert start(home, code).stdout.strip() == "Saved" and start(home, "print(1)").stdout.strip() == "1"
    (home / "sellbird.local.yaml").write_text("persona: {name: x}\n")
    r = start(home, "print('RAN')")
    assert r.returncode != 0 and "RAN" not in r.stdout and "safety mark" in r.stderr


def test_nothing_runs_when_the_gate_is_not_loaded(spaces, tmp_path):
    """Sellbird sends freely when an add-on is missing; a workspace must not."""
    import shutil
    broken = tmp_path / "broken"
    shutil.copytree(ROOT / "engine", broken, ignore=shutil.ignore_patterns("*.dist-info", "tests", "__pycache__"))
    code = "import sellbird.extensions as e; print('RULES', list(e.registry().send_rules))"
    assert "RULES ['revenue.target']" in start(spaces / "one", code).stdout
    r = start(spaces / "one", code, PYTHONPATH=f"{broken}:{SB}")
    assert r.returncode != 0 and "RULES" not in r.stdout and "gate is not loaded" in r.stderr


def test_rev_refuses_what_would_skip_the_gates(spaces):
    for cmd in (["connect"], ["autostart"], ["setup"], ["outbox", "--approve-all"], ["outbox", "--approve", "x"], ["outbox", "--app=x"], ["approve"], ["approver"], ["sending", "resume"], ["social", "approve", "x"], ["social", "on", "buyer_question"]):
        r = rev(spaces, "one", *cmd)
        assert r.returncode != 0 and any(w in r.stdout + r.stderr for w in ("Not available", "your decision", "'s decision", "rev one approve")), cmd
    assert rev(spaces, "nowhere", "rank").returncode == 2


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="about the repository's settings; the private folder moves on")
@pytest.mark.parametrize("name", ["esgweise", "riskweise", "training"])
def test_the_real_workspaces_are_complete_and_closed(name, tmp_path):
    tmp_path = tmp_path / name; tmp_path.mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (tmp_path / f).write_text((ROOT / "workspaces" / name / f).read_text())
    plugin.install(extensions.reset_for_tests())
    book, cfg = Book(tmp_path), load_config(str(tmp_path / "sellbird.yaml"))
    s = book.settings
    assert f"\nslug: {name} " in (tmp_path / "revenue.yaml").read_text()
    assert all(c["cold_contact"] != "open" for c in s["countries"].values())
    assert not any(v["founder_approved"] for v in s["services"].values())
    assert all(v.get(k) for v in s["services"].values() for k in ("problem", "outcome", "educational", "consideration", "commercial", "url"))
    assert cfg.channels.email.require_approval and cfg.channels.email.min_write_score == 1
    assert s.get("plans_need_end_date", False) == (name == "training")
    for role in s["required_roles"]:
        assert book.role_for(s["roles"][role][0]) == role


def test_a_workspace_from_the_first_version_still_opens(env):
    """The live ESGweise database has no as_of or service columns until `load` adds them."""
    home, book, state = env
    with sqlite3.connect(state.db_path) as db:       # an account always has its company in Sellbird's database
        db.execute("INSERT INTO companies (id, name, domain) VALUES ('c', 'Old', 'x.example.com')")
    with sqlite3.connect(book.path) as db:
        db.execute("INSERT INTO accounts (company_id, name, country, segment) VALUES ('c', 'Old', 'AE', 'Listed company')")
        db.execute("INSERT INTO evidence (company_id, kind, claim, source_url, seen_on) VALUES ('c', 'need', 'x', 'https://x.example.com', ?)", (TODAY,))
        db.execute("INSERT INTO buyers VALUES ('p', 'c', 'champion', 'https://x.example.com', ?)", (TODAY,))
    r = Book(home).rank()[0]
    assert r["tier"] == "?" and "0 confirmed as current" in r["buyers"]


def test_kumar_can_decide_at_a_real_terminal(tmp_path):
    import pty
    (tmp_path / "one").mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (tmp_path / "one" / f).write_text(copy_of(f, "one"))
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([account()]))
    assert rev(tmp_path, "one", "load", str(tmp_path / "a.yaml")).returncode == 0

    def typed(answer):
        main, side = pty.openpty()
        os.write(main, (answer + "\n").encode())
        p = subprocess.run([str(ROOT / "engine" / "rev"), "one", "target", "Northwind", "approved", "--reason", "clear gap"],
                           stdin=side, stdout=side, stderr=subprocess.PIPE, env={**os.environ, "REV_WORKSPACES": str(tmp_path)}, timeout=60)
        os.close(side); os.close(main)
        return p.returncode
    assert typed("no") == 1
    assert "Target: proposed" in rev(tmp_path, "one", "rank").stdout
    assert typed("Kumar") == 0
    assert "Target: approved" in rev(tmp_path, "one", "rank").stdout


def test_kumar_sets_a_passphrase_and_approves_at_a_real_terminal(tmp_path):
    import pty
    import select
    import time
    home = tmp_path / "one"; home.mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (home / f).write_text(copy_of(f, "one"))
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([account()]))
    assert rev(tmp_path, "one", "load", str(tmp_path / "a.yaml")).returncode == 0
    state = StateManager(str(home / "data" / "sellbird.db"))

    async def add(n):
        sam = next(p for p in await state.get_contacts_for_company(Book(home).rank()[0]["company_id"]) if p.first_name == "Sam")
        return await state.add_outbox_item(prospect_id=sam.id, to_email=sam.email, subject=f"s{n}", body=f"BODY-{n}", send_at="2026-01-01", kind="reply", step=n)
    ids = [asyncio.run(add(n)) for n in (1, 2)]

    def talk(cmd, *answers):
        main, side = pty.openpty()
        p = subprocess.Popen([str(ROOT / "engine" / "rev"), "one", *cmd], stdin=side, stdout=side, stderr=side, start_new_session=True,
                             env={**os.environ, "REV_WORKSPACES": str(tmp_path)})
        os.close(side); out, mark, answers, end = "", 0, list(answers), time.time() + 40
        while time.time() < end:
            if select.select([main], [], [], 0.1)[0]:
                try:
                    got = os.read(main, 4096)
                except OSError:
                    break
                if not got:
                    break
                out += got.decode(errors="replace")
            elif p.poll() is not None:
                break
            if answers and any(w in out[mark:] for w in ("passphrase: ", "again: ", "later: ")):
                mark = len(out); time.sleep(0.1); os.write(main, (answers.pop(0) + "\n").encode())
        p.wait(10); os.close(main)
        return p.returncode, out
    code, out = talk(["approver"], PASS, PASS)
    assert code == 0 and PASS not in out, out
    assert oct((tmp_path / "approver.json").stat().st_mode)[-3:] == "600"
    code, out = talk(["approve"], "a", "r", "not the passphrase")
    assert code == 1 and "wrong passphrase" in out and "BODY-1" in out and "BODY-2" in out, out
    st = {i: asyncio.run(state.get_outbox_item(i))["status"] for i in ids}
    assert sorted(st.values()) == ["pending_review", "rejected"], st
    code, out = talk(["approve"], "a", PASS)
    assert code == 0 and "Approved 1." in out, out
    assert "approval: approved" in rev(tmp_path, "one", "log").stdout


# ── one report across every workspace ──

def test_the_report_says_what_each_account_waits_for_and_counts_what_happened(env):
    home, _, state = env
    s = yaml.safe_load((home / "revenue.yaml").read_text())
    s["open_questions"] = [{"who": "founder", "first": "the permit", "ask": "Do we hold the permit?"}]
    (home / "revenue.yaml").write_text(yaml.safe_dump(s))
    book = Book(home)

    async def go():
        nonlocal book
        await book.load(state, [account()])
        cid = book.rank()[0]["company_id"]
        got = await book.summary(state)
        assert got["accounts"][0]["waiting"] == "your yes or no as a target" and got["accounts"][0]["domain"] == "northwind.example.com"
        assert (got["accounts"][0]["contacts"], got["accounts"][0]["confirmed"]) == (2, 2)
        assert "Do we hold the permit?" in got["asks"]["founder"] and any("Northwind" in x and "offer" in x for x in got["asks"]["founder"])
        assert "United Arab Emirates is hold" in got["asks"]["adviser"][0]
        await book.decide_target(state, cid, "approved", "clear gap", BY)

        async def waits():
            return (await book.summary(state))["accounts"][0]["waiting"]
        assert await waits() == "the founder's answer on: the permit"
        s["open_questions"] = []; (home / "revenue.yaml").write_text(yaml.safe_dump(s)); book = Book(home)
        assert "the founder's yes to the" in await waits()
        book = clear(home, country=False)
        assert await waits() == "someone who can introduce us"
        pid = next(p.id for p in await state.get_contacts_for_company(cid) if p.first_name == "Sam")
        await book.intro(state, pid, "asked", "Pat Vale", "", "2027-01-12", BY)
        assert await waits() == "the introduction, now at 'asked'"
        await book.intro(state, pid, "declined", "Pat Vale", "Not now", "", BY)
        assert await waits() == "someone who can introduce us"
        await book.intro(state, pid, "introduced", "Pat Vale", "Happy to talk", "", BY)
        await book.qualify(state, pid, {q: "yes" for q in book.settings["qualification"]}, "qualified", BY)
        book.founder(pid, "accepted", "Tuesday is fine", BY)
        await book.meeting(state, pid, "2027-01-12T10:00+04:00", BY)
        await book.deal(state, pid, "won", 5000, "", BY, "Five thousand, agreed")
        got = await book.summary(state)
        assert got["results"] == {"qualified": 1, "meetings": 1, "open_value": 0, "won_value": 5000}
        assert "Sam Rivers is at 'won'" in got["accounts"][0]["waiting"] and len(got["intros"]) == 1 and got["emails_sent"] == 0
        await book.decide_target(state, cid, "rejected", "no budget", BY)
        got = await book.summary(state)
        assert got["accounts"][0]["waiting"] == "nothing: you rejected it" and got["asks"]["adviser"] == []
        s["open_questions"] = [{"who": "nobody", "ask": "?"}]; (home / "revenue.yaml").write_text(yaml.safe_dump(s))
        with pytest.raises(Refused):
            Book(home)
    asyncio.run(go())


def test_one_report_joins_the_workspaces_and_never_hides_one_it_could_not_read(tmp_path):
    spaces = tmp_path / "spaces"
    for n in ("one", "two"):
        (spaces / n).mkdir(parents=True)
        for f in ("revenue.yaml", "sellbird.yaml"):
            (spaces / n / f).write_text(copy_of(f, n).replace("workspace: ESGweise", f"workspace: Firm {n}"))
        assert rev(spaces, n, "init").returncode == 0
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([account()]))
    (tmp_path / "b.yaml").write_text(yaml.safe_dump([account(), account("Second Example", "second.example.com")]))
    assert rev(spaces, "one", "load", str(tmp_path / "a.yaml")).returncode == 0
    assert rev(spaces, "two", "load", str(tmp_path / "b.yaml")).returncode == 0

    def content():
        out = []
        for db in sorted(spaces.glob("*/data/*.db")):
            with sqlite3.connect(db) as c:
                out.append((str(db), list(c.iterdump())))
        return out
    before = content()
    r = rev(spaces, "all", "report")
    assert r.returncode == 0, r.stderr
    assert content() == before                                   # it reads and changes nothing
    assert not (tmp_path / "reports").exists()                   # and saves only when asked
    row = {n: next(x for x in r.stdout.splitlines() if x.startswith(f"| Firm {n}")).split("|") for n in ("one", "two")}
    assert row["one"][2].strip() == "1" and row["two"][2].strip() == "2" and "paused" in row["one"][-2]
    assert "northwind.example.com: Firm one, Firm two" in r.stdout and "INCOMPLETE" not in r.stdout
    assert r.stdout.count("Cold email to United Arab Emirates is hold") == 1

    assert rev(spaces, "all", "report", "--save").returncode == 0
    assert "Firm two" in next((tmp_path / "reports").glob("*.md")).read_text()

    (spaces / "two" / "revenue.yaml").write_text("workspace: Firm two\n")
    r = rev(spaces, "all", "report")
    assert r.returncode == 1 and "INCOMPLETE" in r.stdout and "- two:" in r.stdout and "| Firm one" in r.stdout
    for other in (("run",), ("approve",), ("report", "--send")):
        assert rev(spaces, "all", *other).returncode == 2


def test_the_whole_workflow_runs_in_every_workspace_across_restarts(tmp_path):
    # With a private question open, as on Kumar's machine: the pilot must not depend on private files.
    for n in ("esgweise", "riskweise", "training"):
        (tmp_path / n / "skills").mkdir(parents=True)
        for f in ("revenue.yaml", "sellbird.yaml", "skills/product_knowledge.md", "skills/social_buyer_question.md"):
            (tmp_path / n / f).write_text((ROOT / "workspaces" / n / f).read_text())
        s = yaml.safe_load((tmp_path / n / "revenue.yaml").read_text())          # and with the real one further on
        s["countries"]["AE"]["cold_contact"] = "open"; next(iter(s["services"].values()))["founder_approved"] = offer_text(next(iter(s["services"].values())))
        (tmp_path / n / "revenue.yaml").write_text(yaml.safe_dump(s, sort_keys=False))
        (tmp_path / n / "private.yaml").write_text(yaml.safe_dump({"open_questions": [{"who": "founder", "first": "a private matter", "ask": "PRIVATE?"}]}))
    r = subprocess.run([str(ROOT / "engine" / "rev"), "all", "pilot"], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(tmp_path)})
    assert r.returncode == 0 and "PILOT PASSED" in r.stdout, r.stdout[-1500:] + r.stderr[-1500:]


def test_not_now_needs_a_real_date_and_stops_what_is_queued(env):
    home, book, state = env
    a = account()
    asyncio.run(book.load(state, [a]))
    p = asyncio.run(state.get_contacts_for_company(book.rank()[0]["company_id"]))[0]
    asyncio.run(state.add_outbox_item(prospect_id=p.id, campaign_id="c", step=2, to_email=p.email or "x@example.com", subject="s", body="b",
                                      send_at="2026-01-01T00:00:00", status="approved", provider="smtp", approved_by="you"))
    for on, why in (("next year", "budget"), ("2027-02-01", " ")):
        with pytest.raises(Refused):
            asyncio.run(book.later(state, p.id, on, why, "Kumar"))
    with pytest.raises(Refused):
        asyncio.run(book.later(state, "nobody", "2027-02-01", "budget", "Kumar"))
    asyncio.run(book.later(state, p.id, "2027-02-01", "budget", "Kumar"))
    assert [i["status"] for i in asyncio.run(state.get_outbox(limit=10))] == ["rejected"]


def test_found_companies_need_a_source_and_are_not_accounts(env):
    home, book, state = env
    good = {"name": "Fernhill", "domain": "fernhill.example.com", "url": "https://list.example.com/a", "seen_on": "2026-12-01"}
    with pytest.raises(Refused):
        asyncio.run(book.suggest(state, [good, {**good, "domain": "b.example.com", "url": ""}]))
    assert asyncio.run(book.candidates(state)) == []            # all or nothing
    assert asyncio.run(book.suggest(state, [good])) == 1 and asyncio.run(book.suggest(state, [good])) == 0
    assert [c["name"] for c in asyncio.run(book.candidates(state))] == ["Fernhill"] and book.rank() == []
