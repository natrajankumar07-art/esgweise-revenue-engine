"""One test for each problem an outside code review found on 23 December 2026."""
import asyncio
import json
import os
import sys
import sqlite3
import subprocess
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import yaml
from test_intel import SOON, PAST, build, firm, three  # noqa: F401  (three is a fixture)
from test_workflow import BY, CLIMATE, GHG, ROOT, TODAY, Brain, Mailbox, account, clear, copy_of, env, ev, rev, sender, verify, write_campaign  # noqa: F401

from revenue_engine import plugin
from revenue_engine.core import Book, Refused, load_settings, offer_text

D = "northwind.example.com"
go = asyncio.run


def people(book, state, name=None):
    cid = next(r["company_id"] for r in book.rank() if name is None or r["name"] == name)
    return {p.first_name: p for p in go(state.get_contacts_for_company(cid))}


def reply(state, pid, text="Can we talk now?"):
    import json
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO conversations (id, prospect_id, thread_json) VALUES (?, ?, ?)", (text, pid, json.dumps([{"sender": "prospect", "content": text}])))


def queue(state, pid, n=1, status="approved", at="2026-01-01T00:00:00"):
    return [go(state.add_outbox_item(prospect_id=pid, campaign_id=f"c{i}", step=2, to_email="x@example.com", subject="s", body="b", send_at=at, status=status, provider="smtp"))
            for i in range(n)]


def test_loading_again_updates_a_known_buyer(env):
    _, book, state = env
    go(book.load(state, [account()])); go(verify(state, f"sam@{D}"))
    a = account(); a["buyers"][0].update(title="Chief Financial Officer", email=f"s.rivers@{D}")
    go(book.load(state, [a]))
    sam = people(book, state)["Sam"]
    assert (sam.title, sam.email, sam.email_status) == ("Chief Financial Officer", f"s.rivers@{D}", "guess")
    go(verify(state, sam.email)); go(book.load(state, [a]))
    assert people(book, state)["Sam"].email_status == "verified"      # the same address keeps its check


def test_a_reply_ends_the_wait(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]
    reply(state, sam.id, "Not now.")
    go(book.later(state, sam.id, SOON, "budget", BY))
    assert not any("Sam Rivers replied" in x for x in go(book.todo(state)))
    reply(state, sam.id, "Budget approved.")
    assert any("Sam Rivers replied" in x for x in go(book.todo(state)))


def test_not_now_cancels_mail_behind_five_hundred_others(env):
    _, book, state = env
    go(book.load(state, [account()])); who = people(book, state)
    with sqlite3.connect(state.db_path) as c:
        c.executemany("INSERT INTO outbox (id, prospect_id, campaign_id, step, to_email, subject, body, send_at, status) VALUES (?,?,?,1,'l@example.com','s','b','2025-01-01','sent')",
                      [(f"o{i}", who["Lee"].id, f"old{i}") for i in range(600)])
    item, = queue(state, who["Sam"].id, at="2027-01-01T00:00:00")
    go(book.later(state, who["Sam"].id, SOON, "budget", BY))
    assert go(state.get_outbox_item(item))["status"] == "rejected"


def test_the_send_gate_knows_a_person_who_opted_out_under_another_address(three, monkeypatch):
    root, spaces = three
    book, state = spaces["esgweise"]
    p = people(book, state, "Shared Example")["Esgweise"]
    book = clear(root / "esgweise"); go(book.decide_target(state, p.company_id, "approved", "x", BY))
    monkeypatch.setattr(plugin, "home", lambda: root / "esgweise"); monkeypatch.setattr(plugin.approval, "problem", lambda *a: ("", ""))
    check = SimpleNamespace(item={"to_email": "e.b@shared.example.com", "created_at": "2099-01-01T00:00:00"}, config=None, cold=True, prospect=p)
    assert go(plugin.target_gate(check)) is None
    with sqlite3.connect(root / "riskweise/data/sellbird.db") as c:
        c.execute("UPDATE prospects SET first_name=?, last_name=?, email='other@shared.example.com', status='opted_out' WHERE company_id IN (SELECT id FROM companies WHERE domain='shared.example.com')", (p.first_name, p.last_name))
    assert "asked riskweise not to write" in go(plugin.target_gate(check)).reason


@pytest.mark.parametrize("kind,value,reason,stops", [
    ("domain", "example.com", "opted_out", True), ("domain", D, "manual", True), ("domain", "other.example.com", "manual", False),
    ("address", f"sam@{D}", "opted_out", True), ("address", f"sam@{D}", "bounced", False)])
def test_an_opt_out_covers_subdomains_and_a_bounce_is_not_one(env, kind, value, reason, stops):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]
    go(state.add_suppression(kind, value, reason))
    listed = str(build(book, state)[0]["campaign"].get("write_to"))
    assert ("Sam Rivers" not in listed) == stops
    assert ("Lee Marsh" not in listed) == (stops and kind == "domain")       # Lee has no address on file
    if stops:
        with pytest.raises(Refused, match="opted out"):
            go(book.intro(state, sam.id, "introduced", "A Friend", "met", "", BY))
    else:
        go(book.decide_target(state, sam.company_id, "approved", "x", BY))
        go(book.intro(state, sam.id, "introduced", "A Friend", "met", "", BY))


def test_the_do_not_contact_list_in_the_settings_counts(env):
    home, book, state = env
    go(book.load(state, [account()])); f = home / "sellbird.yaml"
    f.write_text(f.read_text().replace("do_not_contact: []", f"do_not_contact: ['{D}']"))
    assert build(book, state)[0]["call"] == "do not contact"


def test_follow_ups_never_mix_two_companies_and_use_todays_facts(env):
    home, book, state = env
    other = account("Meadow Example", "meadow.example.com")
    other["evidence"] = [ev("stated_need", "MEADOW-FACT", "meadow.example.com", GHG)]
    first = account(); first["evidence"].append(ev("trigger", "OLD-DEADLINE", D) | {"due": SOON})
    go(book.load(state, [first, other]))
    for r in book.rank():
        go(book.decide_target(state, r["company_id"], "approved", "x", BY))
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE prospects SET email_status='verified', email_verified=1")
        c.execute("INSERT INTO prospects (id, first_name, last_name, email, email_status, status, score, personalization_notes) VALUES ('scout','Pat','Found','pat@found.example.com','verified','new',75,'SCOUT-FIND')")
    book.write("UPDATE evidence SET due = ? WHERE claim = 'OLD-DEADLINE'", (PAST,))        # the date passes after loading
    prompts = go(write_campaign(home, state)).prompts
    assert prompts and any("MEADOW-FACT" in p for p in prompts)
    assert not any("MEADOW-FACT" in p and "climate risk plan is under way" in p for p in prompts)
    assert not any("OLD-DEADLINE" in p or "SCOUT-FIND" in p for p in prompts)
    assert not any("found.example.com" in i["to_email"] for i in go(state.get_outbox()))


def test_one_website_is_one_company(env):
    _, book, state = env
    go(book.load(state, [account()])); go(book.load(state, [{**account(), "domain": f"https://www.{D}/"}]))
    assert len(book.rank()) == 1
    for bad in ([account("Another Firm", D)], [account("Bank Example", "b.example.com"), account("Finance Example", "www.b.example.com")]):
        with pytest.raises(Refused, match="not both|twice"):
            go(book.load(state, bad))
    assert [r["name"] for r in book.rank()] == ["Northwind Example PJSC"]


@pytest.mark.parametrize("flip", [False, True])
def test_the_dated_plan_counts_whatever_the_order(three, flip):
    _, spaces = three
    book, state = spaces["training"]; s = book.settings; svc = next(iter(s["services"])); d = "two.example.com"
    plans = [ev("stated_need", "UNDATED", d, svc), ev("stated_need", "DATED", d, svc) | {"due": str(date.today() + timedelta(days=200))}]
    a = account("Two Example", d, segment=next(iter(s["segments"])), evidence=(plans[::-1] if flip else plans) + [ev("scale", "Big.", d, "large")])
    a["buyers"] = [{**a["buyers"][1], "title": s["roles"]["economic_buyer"][0]}]
    go(book.load(state, [a]))
    r = next(r for r in build(book, state) if r["account"]["name"] == "Two Example")
    assert r["call"] == "qualified" and [x["claim"] for x in r["campaign"]["may_state"]] == ["DATED"] and r["campaign"]["ask_do_not_state"] == ["UNDATED"]


def test_looking_at_an_introduction_does_not_reset_it(tmp_path):
    home = tmp_path / "one"; home.mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (home / f).write_text(copy_of(f, "one"))
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([account()]))
    assert rev(tmp_path, "one", "load", str(tmp_path / "a.yaml")).returncode == 0
    book = Book(home); pid = book.rows("SELECT prospect_id FROM buyers WHERE role = 'champion'")[0]["prospect_id"]
    book.log(pid, "intro", "introduced", {"via": "Dana", "status": "introduced", "outcome": "met", "follow_up": ""}, BY)
    r = rev(tmp_path, "one", "intro", "Sam")
    assert r.returncode == 0 and "introduced, via Dana" in r.stdout and book.decision(pid, "intro")["decision"] == "introduced"
    r = rev(tmp_path, "one", "intro", "Sam", "--via", "Dana")
    assert r.returncode == 1 and "already introduced" in r.stderr


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="only in the repository, not in the private folder")
def test_the_approval_key_and_private_files_are_ignored_by_git():
    for f in ("approver.json", "esgweise/private.yaml", "esgweise/.env", "training/research/a.yaml", "riskweise/data/revenue.db", "esgweise/drafts/a.md"):
        assert subprocess.run(["git", "check-ignore", "-q", f"workspaces/{f}"], cwd=ROOT).returncode == 0, f
    assert subprocess.run(["git", "check-ignore", "-q", "workspaces/esgweise/revenue.yaml"], cwd=ROOT).returncode == 1


def test_an_open_question_that_stops_everything_stops_cold_email(env):
    home, book, state = env
    go(book.load(state, [account()])); r = book.rank()[0]; pid = people(book, state)["Sam"].id
    go(book.decide_target(state, r["company_id"], "approved", "x", BY))
    assert clear(home).cold_verdict(r["company_id"], pid) == ""
    s = yaml.safe_load((home / "revenue.yaml").read_text()); s["open_questions"] = [{"who": "founder", "first": "the permit", "ask": "?"}]
    (home / "revenue.yaml").write_text(yaml.safe_dump(s))
    assert "the permit" in Book(home).cold_verdict(r["company_id"], pid)


def test_the_best_source_counts_whatever_the_order(env):
    _, book, state = env
    a = account(); need, size = a["evidence"][1], a["evidence"][2]
    a["evidence"] = [{**need, "url": "https://news.example.org/a"}, {**size, "url": "https://news.example.org/b"}, need, size]
    go(book.load(state, [a])); r = build(book, state)[0]
    assert r["call"] == "qualified" and book.rank()[0]["parts"]["scale"] == 20
    with pytest.raises(Refused, match="two services"):
        go(book.load(state, [account(evidence=[need, {**need, "service": GHG}])]))


def test_the_founder_brief_leaves_out_what_is_private_or_past(env):
    _, book, state = env
    a = account(); a["evidence"] += [ev("trigger", "GONE-DATE", D) | {"due": PAST}, ev("unverified", "OPEN-POINT", D)]
    go(book.load(state, [a])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY))
    text = go(book.brief(state, sam.id))
    assert "PRIVATE-NOTE" not in text and "GONE-DATE" not in text and text.index("Not confirmed") < text.index("OPEN-POINT")


def test_a_lead_decided_again_needs_the_founder_again(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    yes = {q: "x" for q in book.settings["qualification"]}
    go(book.qualify(state, sam.id, yes, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY))
    go(book.qualify(state, sam.id, yes, "qualified", BY))
    assert any("Ask the founder about Sam" in x for x in go(book.todo(state)))
    with pytest.raises(Refused, match="founder has not accepted"):
        go(book.meeting(state, sam.id, f"{SOON}T11:00+04:00", BY))
    go(book.qualify(state, sam.id, {"reason": "conflict"}, "rejected", BY))
    with pytest.raises(Refused, match="no longer qualified"):
        go(book.deal(state, sam.id, "proposal", 5, "", BY, "scope"))


def test_an_exact_name_wins_over_a_longer_one(env):
    _, book, state = env
    go(book.load(state, [account("Example Bank", "a.example.com"), account("Example Bank Capital", "b.example.com")]))
    assert plugin._pick_account(book, "example bank")["name"] == "Example Bank"
    with pytest.raises(Refused, match="matches 2"):
        plugin._pick_account(book, "Example B")


def test_older_accounts_get_their_workspace_on_the_next_load(env):
    home, book, state = env
    go(book.load(state, [account()])); book.write("UPDATE accounts SET workspace = ''")
    book.upgrade()
    assert book.rows("SELECT workspace FROM accounts") == [{"workspace": "esgweise"}]


@pytest.mark.parametrize("whole_folder", [False, True])
def test_an_unlabelled_database_from_another_workspace_is_never_adopted(three, whole_folder):
    root, spaces = three
    spaces["esgweise"][0].write("UPDATE accounts SET workspace = ''")
    for f in ("revenue.db", "sellbird.db") if whole_folder else ("revenue.db",):
        (root / "riskweise/data" / f).write_bytes((root / "esgweise/data" / f).read_bytes())
    for _ in range(2):          # and trying again doesn't help
        with pytest.raises(Refused, match="may belong to another workspace"):
            Book(root / "riskweise").upgrade()
    with sqlite3.connect(root / "riskweise/data/revenue.db") as c:
        assert {w for (w,) in c.execute("SELECT workspace FROM accounts")} == {""}
    Book(root / "esgweise").upgrade()       # its own unlabelled accounts are still accepted
    assert {a["workspace"] for a in Book(root / "esgweise").rows("SELECT workspace FROM accounts")} == {"esgweise"}


def test_the_to_do_list_and_report_respect_a_sister_opt_out(three):
    root, spaces = three
    book, state = spaces["esgweise"]
    p = people(book, state, "Shared Example")["Esgweise"]
    go(book.decide_target(state, p.company_id, "approved", "x", BY)); reply(state, p.id)
    assert any(p.full_name() in x for x in go(book.todo(state)))
    go(spaces["riskweise"][1].add_suppression("domain", "shared.example.com", "opted_out"))
    assert not any(p.full_name() in x for x in go(book.todo(state)))
    row = next(a for a in go(book.summary(state))["accounts"] if a["name"] == "Shared Example")
    assert row["waiting"] == "nothing: they asked us not to write"


@pytest.mark.parametrize("change", ["UPDATE accounts SET company_id = 'unknown' || company_id", "UPDATE accounts SET segment = 'Not ours'",
                                    "UPDATE evidence SET service = 'Not ours' WHERE kind = 'stated_need'"])
def test_each_sign_of_a_foreign_database_is_enough_alone(three, change):
    root, spaces = three
    book, _ = spaces["riskweise"]
    book.write("UPDATE accounts SET workspace = ''"); Book(root / "riskweise")
    book.write(change)
    with pytest.raises(Refused, match="may belong to another workspace"):
        Book(root / "riskweise")


# ── second review, 23 December 2026 ──

def change(home, f):
    s = yaml.safe_load((home / "revenue.yaml").read_text()); f(s); (home / "revenue.yaml").write_text(yaml.safe_dump(s)); return Book(home)


def approved(book, state, name="Northwind Example PJSC"):
    go(book.decide_target(state, next(r["company_id"] for r in book.rank() if r["name"] == name), "approved", "x", BY))


def test_deleting_the_last_open_question_leaves_a_working_workspace(env):
    home, book, state = env
    go(book.load(state, [account()]))
    for empty in (None, "gone"):
        b = change(home, lambda s: s.update(open_questions=None) if empty is None else s.pop("open_questions"))
        assert go(b.todo(state)) and go(b.summary(state)) and build(b, state)


def test_an_address_typed_in_capitals_still_matches_the_reply(env):
    _, book, state = env
    go(book.load(state, [account()]))
    a = account(); a["buyers"][0]["email"] = f" S.Rivers@{D.title()} "
    go(book.load(state, [a]))
    assert go(state.get_prospect_by_email(f"s.rivers@{D}")).first_name == "Sam"


def test_a_running_plan_comes_before_a_stronger_one_that_may_be_over(three):
    _, spaces = three
    book, state = spaces["training"]; s = book.settings; d = "two.example.com"
    best, weaker = sorted(s["services"], key=lambda x: -s["services"][x].get("fit", 1.0))[0], sorted(s["services"], key=lambda x: s["services"][x].get("fit", 1.0))[0]
    a = account("Two Example", d, segment=next(iter(s["segments"])), evidence=[ev("stated_need", "UNDATED", d, best), ev("stated_need", "DATED", d, weaker) | {"due": str(date.today() + timedelta(days=200))}])
    a["buyers"] = []
    go(book.load(state, [a])); cid = next(r["company_id"] for r in book.rank() if r["name"] == "Two Example")
    assert s["services"][best].get("fit", 1.0) > s["services"][weaker].get("fit", 1.0) and book.offer(cid)["service"] == weaker


@pytest.mark.parametrize("days,due,counts", [(30, "", True), (120, "", False), (120, SOON, True)])
def test_an_undated_buying_signal_is_news_for_ninety_days(env, days, due, counts):
    _, book, state = env
    e = ev("intent", "TENDER", D) | {"as_of": str(date.today() - timedelta(days=days))} | ({"due": due} if due else {})
    a = account(); a["evidence"].append(e); go(book.load(state, [a])); r = build(book, state)[0]
    assert ("TENDER" in book.rank()[0]["intent"]) == counts and ("TENDER" in str(r["campaign"]["may_state"])) == counts and ("TENDER" in str(r["checks"]["timing"])) == counts


def test_the_writer_is_told_what_is_only_a_guess(env):
    _, book, state = env
    a = account(); a["evidence"] += [ev("observed_gap", "MY-GUESS", D, GHG), ev("trigger", "HEARSAY", D) | {"url": "https://news.example.org/x"}, ev("trigger", "OFFICIAL", D)]
    go(book.load(state, [a])); notes = people(book, state)["Sam"].personalization_notes.split(" | ")
    asks = [n for n in notes if n.startswith("NOT CONFIRMED")]
    assert len(asks) == 2 and "MY-GUESS" in str(asks) and "HEARSAY" in str(asks) and any(n.startswith("OFFICIAL") for n in notes)


@pytest.mark.parametrize("how", ["service", "wording"])
def test_an_email_with_an_earlier_offer_is_never_sent(env, monkeypatch, how):
    home, book, state = env
    a = account(); go(book.load(state, [a])); book = clear(home); approved(book, state)
    p = people(book, state)["Sam"]; item = {"to_email": f"sam@{D}", "created_at": "2099-01-01T00:00:00"}
    monkeypatch.setattr(plugin, "home", lambda: home); monkeypatch.setattr(plugin.approval, "problem", lambda *a: ("", ""))
    gate = lambda i: go(plugin.target_gate(SimpleNamespace(item=i, config=None, cold=True, prospect=p)))
    assert gate(item) is None
    old = {**item, "created_at": "2020-01-01T00:00:00"}
    if how == "service":
        a["evidence"] = [ev("stated_need", "Another need.", D, GHG)]
        go(book.load(state, [a]))
    else:
        change(home, lambda s: s["services"][CLIMATE].update(consideration="Something else."))
        assert "founder has not approved" in gate(item).reason
        change(home, lambda s: s["services"][CLIMATE].update(founder_approved=offer_text(s["services"][CLIMATE])))
        assert "has changed" in gate(item).reason          # held until the Writer has the new wording
        go(Book(home).before_writing(state))
    assert "earlier offer" in gate(old).reason and gate(item) is None


def test_a_reload_that_cannot_finish_changes_nothing(env):
    _, book, state = env
    a = account(); a["buyers"][0].pop("email", None); go(book.load(state, [a, account("Meadow Example", "meadow.example.com")]))
    before = book.rows("SELECT * FROM buyers ORDER BY 1") + book.rows("SELECT * FROM evidence ORDER BY id")
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO prospects (id, first_name, last_name, email, linkedin_url, company_id) SELECT 'x', 'Samuel', 'Rivers', 'taken@example.com', 'https://li.example.com/x', id FROM companies WHERE domain = 'meadow.example.com'")
    for field, value in (("email", "Taken@example.com"), ("linkedin", "https://li.example.com/x")):
        for first in ("Sam", "Newcomer"):              # someone we know, and someone new
            bad = account(); bad["buyers"][0].update({"first_name": first, field: value})
            with pytest.raises(Refused, match="already saved for Samuel Rivers at Meadow"):
                go(book.load(state, [bad]))
    two = account(); two["buyers"][0]["email"] = two["buyers"][1]["email"] = "same@example.com"
    with pytest.raises(Refused, match="two people"):
        go(book.load(state, [two]))
    assert before == book.rows("SELECT * FROM buyers ORDER BY 1") + book.rows("SELECT * FROM evidence ORDER BY id")


@pytest.mark.parametrize("key", ["segments", "countries", "scale"])
def test_a_renamed_setting_names_the_account(env, key):
    home, book, state = env
    go(book.load(state, [account()])); a = book.rows("SELECT * FROM accounts")[0]
    old = {"segments": a["segment"], "countries": a["country"], "scale": "large"}[key]
    b = change(home, lambda s: s[key].update({"Renamed": s[key].pop(old)}))
    with pytest.raises(Refused, match="Northwind.*no longer has"):
        b.rank()


def test_a_rejected_lead_gets_no_meeting(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    assert any("Agree a time with Sam" in x for x in go(book.todo(state)))
    go(book.qualify(state, sam.id, {"reason": "conflict"}, "rejected", BY))
    assert not any("Sam Rivers" in x for x in go(book.todo(state))) and all(not r["founder_accepted"] for r in go(book.report(state)).values())


@pytest.mark.parametrize("how", ["introduced", "asked", "lead"])
def test_no_cold_email_to_someone_we_already_talk_to(env, how):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    item, = queue(state, sam.id)
    assert book.cold_verdict(sam.company_id, sam.id) == ""
    if how == "lead":
        go(book.qualify(state, sam.id, {"reason": "no budget"}, "rejected", BY))
    else:
        go(book.intro(state, sam.id, how, "Dana", "met", SOON, BY))
    assert "no cold email" in book.cold_verdict(sam.company_id, sam.id)
    assert go(state.get_outbox_item(item))["status"] == ("approved" if how == "asked" else "rejected")


def test_a_buyer_parked_for_lack_of_facts_comes_back_with_them(env):
    _, book, state = env
    go(book.load(state, [account()])); approved(book, state)
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE prospects SET status = CASE first_name WHEN 'Sam' THEN 'no_tip' ELSE 'contacted' END")
    go(book.load(state, [account()])); who = people(book, state)
    assert (who["Sam"].status, who["Lee"].status) == ("new", "contacted")


def test_setting_up_takes_only_files_sellbird_ships(tmp_path):
    """Through Sellbird's own start-up, which copies files before any command runs."""
    src, home = tmp_path / "sellbird", tmp_path / "one"; (src / "skills").mkdir(parents=True); home.mkdir()
    for f in ("shipped.md", "competitive_intel.md"):
        (src / "skills" / f).write_text(f)
    for f in ("revenue.yaml", "sellbird.yaml"):
        (home / f).write_text(copy_of(f, "one"))
    subprocess.run(["git", "init", "-q", str(src)], check=True); subprocess.run(["git", "-C", str(src), "add", "skills/shipped.md"], check=True)
    (src / "sellbird").mkdir(); subprocess.run(["git", "-C", str(src), "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "x"], check=True)
    (src / "skills" / "shipped.md").write_text("edited for another business")
    def start():
        code = f"import sys, pathlib, sellbird.home as h; h.bundled_defaults = lambda: pathlib.Path({str(src)!r}); from sellbird import cli; sys.argv = ['sellbird', 'revenue', 'init']; cli.main()"
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=home, env={**os.environ, "SELLBIRD_HOME": str(home), "PYTHONPATH": str(ROOT / "engine")})
    (src / ".git" / "HEAD").rename(src / "HEAD"); r = start()
    assert not (home / "skills").exists() and "nothing was copied" in r.stdout + r.stderr or "Could not prepare" in r.stderr
    (src / "HEAD").rename(src / ".git" / "HEAD"); r = start()
    assert r.returncode == 0 and [f.name for f in (home / "skills").iterdir()] == ["shipped.md"], r.stderr
    assert (home / "skills" / "shipped.md").read_text() == "shipped.md"


def test_every_target_country_has_official_sources(three):
    _, spaces = three
    ends = {"AE": ".ae", "QA": ".qa", "KW": ".kw", "OM": ".om", "SA": ".sa", "BH": ".bh", "IN": ".in"}
    for n, (book, _) in spaces.items():
        for c in book.settings["countries"]:
            assert any(d.endswith(ends[c]) for d in book.settings["primary_sources"]), (n, c)


# ── attack on copies of the real databases, 23 December 2026 ──

def test_a_company_that_opted_out_is_proposed_nowhere(three):
    root, spaces = three
    book, state = spaces["esgweise"]
    cid = next(r["company_id"] for r in book.rank() if r["name"] == "Shared Example")
    assert "Shared Example" in str(go(book.todo(state))) and "Shared Example" in str(go(book.summary(state))["asks"])
    go(spaces["riskweise"][1].add_suppression("domain", "shared.example.com", "opted_out"))
    assert "Shared Example" not in str(go(book.todo(state))) and "Shared Example" not in str(go(book.summary(state))["asks"])
    assert book.rank()[-1]["name"] == "Shared Example" and book.rank()[-1]["closed"] == "riskweise"
    with pytest.raises(Refused, match="asked riskweise not to write"):
        go(book.decide_target(state, cid, "approved", "x", BY))
    go(book.decide_target(state, cid, "rejected", "opted out", BY))


def test_the_founder_approves_words_and_an_edit_cancels_it(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    assert book.cold_verdict(sam.company_id, sam.id) == ""
    for bad in (dict(consideration="A bigger promise."), dict(outcome="A full inventory."), dict(founder_approved=True), dict(founder_approved="")):
        clear(home); b = change(home, lambda s: s["services"][CLIMATE].update(bad)); go(b.before_writing(state))
        assert "founder has not approved" in b.cold_verdict(sam.company_id, sam.id) and not build(b, state)[0]["campaign"]["founder_approved_offer"]
        change(home, lambda s: s["services"][CLIMATE].update(consideration=book.settings["services"][CLIMATE]["consideration"], outcome=book.settings["services"][CLIMATE]["outcome"]))


# ── third review, 23 December 2026 ──

@pytest.mark.parametrize("kind", ["reply", "sequence"])
def test_an_opt_out_elsewhere_stops_answers_too(three, monkeypatch, kind):
    root, spaces = three
    book, state = spaces["esgweise"]; p = people(book, state, "Shared Example")["Esgweise"]
    monkeypatch.setattr(plugin, "home", lambda: root / "esgweise"); monkeypatch.setattr(plugin.approval, "problem", lambda *a: ("", ""))
    check = SimpleNamespace(item={"to_email": "e@shared.example.com", "kind": kind}, config=None, cold=kind == "sequence", prospect=p)
    assert kind == "sequence" or go(plugin.target_gate(check)) is None
    go(spaces["riskweise"][1].add_suppression("domain", "shared.example.com", "opted_out"))
    assert "asked riskweise not to write" in go(plugin.target_gate(check)).reason


@pytest.mark.parametrize("written", ["shared.example.com", ["a.example.com, shared.example.com"], ["Pat <pat@shared.example.com>"]])
def test_every_way_sellbird_reads_a_do_not_contact_list_counts(three, written):
    root, spaces = three
    f = root / "riskweise/sellbird.yaml"; f.write_text(f.read_text().replace("do_not_contact: []", f"do_not_contact: {written!r}"))
    book = spaces["esgweise"][0]
    assert book.opted_out("shared.example.com", "pat@shared.example.com") == "riskweise" and not book.opted_out("other.example.com", "x@other.example.com")


def test_nothing_is_written_for_someone_who_opted_out_elsewhere(three):
    root, spaces = three
    book, state = spaces["esgweise"]; p = people(book, state, "Shared Example")["Esgweise"]
    go(book.decide_target(state, p.company_id, "approved", "x", BY)); go(book.before_writing(state))
    assert people(book, state, "Shared Example")["Esgweise"].score > 0
    go(spaces["riskweise"][1].add_suppression("domain", "shared.example.com", "opted_out")); go(book.before_writing(state))
    assert people(book, state, "Shared Example")["Esgweise"].score == 0


def test_a_date_without_dashes_is_the_same_date(env):
    _, book, state = env
    for due, over in ((PAST, True), (SOON, False)):
        a = account(); a["evidence"] = [ev("trigger", "RULE", D) | {"due": due.replace("-", "")}]
        go(book.load(state, [a]))
        assert book.rows("SELECT due FROM evidence")[0]["due"] == due and (book.evidence(book.rank()[0]["company_id"]) == []) == over


def test_a_sellbird_database_from_another_workspace_is_refused(three):
    root, _ = three
    mine = (root / "riskweise/data/sellbird.db").read_bytes()
    (root / "riskweise/data/sellbird.db").write_bytes((root / "esgweise/data/sellbird.db").read_bytes())
    with pytest.raises(Refused, match="may belong to another workspace"):
        Book(root / "riskweise")
    (root / "riskweise/data/sellbird.db").write_bytes(mine); Book(root / "riskweise")


def test_a_second_introducer_does_not_undo_the_first(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.intro(state, sam.id, "asked", "Dana", "", SOON, BY)); go(book.intro(state, sam.id, "to_ask", "Omar", "", "", BY))
    assert "via Dana is at 'asked'" in book.cold_verdict(sam.company_id, sam.id)
    go(book.intro(state, sam.id, "introduced", "Dana", "met", "", BY))
    for step in ("to_ask", "declined"):
        with pytest.raises(Refused, match="Dana already introduced"):
            go(book.intro(state, sam.id, step, "Omar", "no", "", BY))
    assert "via Dana is at 'introduced'" in book.cold_verdict(sam.company_id, sam.id)


def test_an_old_size_without_a_band_is_not_known(env):
    _, book, state = env
    go(book.load(state, [account()])); book.write("UPDATE evidence SET service = '' WHERE kind = 'scale'")
    assert book.rank()[0]["parts"]["scale"] == 0 and "not known" in str(book.rank()[0]["why"])


def test_names_in_arabic_are_told_apart(env):
    _, book, state = env
    one, two = account("شركة المثال الأول", "one.example.com"), account("شركة المثال الثاني", "two.example.com")
    for a in (one, two):
        a["buyers"] = []
    go(book.load(state, [one, two])); go(book.load(state, [one, two]))
    assert len(book.rank()) == 2
    with pytest.raises(Refused, match="not both"):
        go(book.load(state, [{**one, "domain": "third.example.com"}]))


def test_a_candidate_and_its_account_are_one_company(env):
    _, book, state = env
    assert go(book.suggest(state, [{"name": "Northwind", "domain": f"https://www.{D}/about", "url": f"https://{D}", "seen_on": TODAY}])) == 1
    assert [c["domain"] for c in go(book.candidates(state))] == [D]
    go(book.load(state, [account()])); assert go(book.candidates(state)) == []


def test_a_company_listed_twice_in_a_file_is_refused(env):
    _, book, state = env
    with pytest.raises(Refused, match="twice"):
        go(book.load(state, [account(), account(domain=f"www.{D}")]))
    assert book.rank() == []


@pytest.mark.parametrize("value", [0, -5])
def test_a_win_never_erases_its_value(env, value):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, "proposal", 1000, "", BY, "scope"))
    with pytest.raises(Refused, match="above 0"):
        go(book.deal(state, sam.id, "won", value, "", BY, "signed"))
    go(book.deal(state, sam.id, "won", None, "", BY, "signed"))
    assert go(state.person_record(sam.id))["person"]["deal_value"] == 1000


# ── fourth review, 23 December 2026 ──

def test_not_now_holds_mail_written_afterwards(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.later(state, sam.id, SOON, "budget", BY)); go(book.before_writing(state))
    assert "come back on" in book.cold_verdict(sam.company_id, sam.id) and people(book, state)["Sam"].score == 0 and people(book, state)["Lee"].score == 0
    go(book.later(state, sam.id, TODAY, "budget", BY)); assert book.cold_verdict(sam.company_id, sam.id) == "" and people(book, state)["Lee"].score > 0


def test_a_bounce_elsewhere_is_not_an_opt_out_at_the_gate(three):
    _, spaces = three
    go(spaces["riskweise"][1].add_suppression("address", "e@shared.example.com", "bounced"))
    assert spaces["esgweise"][0].elsewhere("e@shared.example.com") == ("", "")
    go(spaces["training"][1].add_suppression("address", "e@shared.example.com", "complaint"))
    assert spaces["esgweise"][0].elsewhere("e@shared.example.com")[0] == "stop"


@pytest.mark.parametrize("to", ["cro@mail.shared.example.com", "cro@othermail.example.org"])
def test_the_ninety_day_gap_is_per_company_not_per_address(three, to):
    _, spaces = three
    book, state = spaces["riskweise"]; p = people(book, state, "Shared Example")["Riskweise"]
    item, = queue(state, p.id, status="sent")
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET to_email = ?, sent_at = datetime('now', '-1 day') WHERE id = ?", (to, item))
    mine = spaces["esgweise"][0]
    assert mine.elsewhere("cfo@shared.example.com", "shared.example.com")[0] == "wait" and mine.elsewhere("x@else.example.com", "else.example.com") == ("", "")


def test_a_new_name_on_a_saved_address_is_refused(env):
    _, book, state = env
    go(book.load(state, [account()])); a = account(); sam = people(book, state)["Sam"]
    a["buyers"][0].update(first_name="Dana", last_name="Cole", email=sam.email)
    with pytest.raises(Refused, match="already saved for Sam Rivers"):
        go(book.load(state, [a]))
    assert people(book, state)["Sam"].title == sam.title


def test_no_meeting_with_someone_who_opted_out_elsewhere(three):
    _, spaces = three
    book, state = spaces["esgweise"]; p = people(book, state, "Shared Example")["Esgweise"]; reply(state, p.id)
    go(book.qualify(state, p.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY))
    book.founder(p.id, "accepted", "Tuesday", BY)
    go(spaces["riskweise"][1].add_suppression("domain", "shared.example.com", "opted_out"))
    for step in (lambda: go(book.brief(state, p.id)), lambda: book.founder(p.id, "accepted", "Tuesday", BY), lambda: go(book.meeting(state, p.id, f"{SOON}T10:00+04:00", BY))):
        with pytest.raises(Refused, match="opted out"):
            step()


@pytest.mark.parametrize("how", ["introduced", "qualified"])
def test_no_cold_email_to_a_colleague_of_a_warm_contact(env, how):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    assert book.cold_verdict(who["Lee"].company_id, who["Lee"].id) == ""
    go(book.intro(state, who["Sam"].id, "introduced", "Dana", "met", "", BY))
    if how == "qualified":
        go(book.qualify(state, who["Sam"].id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY))
    assert "a colleague" in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)
    go(book.qualify(state, who["Sam"].id, {"reason": "no budget"}, "rejected", BY))
    assert book.cold_verdict(who["Lee"].company_id, who["Lee"].id) == ""


def test_an_old_adviser_no_longer_counts(env):
    _, book, state = env
    old = ev("incumbent", "OLD-ADVISER", D) | {"as_of": str(date.today() - timedelta(days=700))}
    a = account(); a["evidence"].append(old); go(book.load(state, [a])); r = build(book, state)[0]
    assert r["call"] == "qualified" and r["already_there"] == []
    a["evidence"][-1] = ev("incumbent", "NEW-ADVISER", D); go(book.load(state, [a])); r = build(book, state)[0]
    assert r["call"] != "qualified" and r["already_there"] == ["NEW-ADVISER"]


def test_ordinary_names_and_links_are_not_secrets(env):
    home, _, _ = env
    s = change(home, lambda s: s["services"].update({"Company secretary training": {**s["services"][CLIMATE], "url": "https://www.x.example/risk-management-framework-guide"}})).settings
    assert "Company secretary training" in s["services"]
    for bad in (lambda s: s["services"].update(smtp_password="x"), lambda s: s["services"][CLIMATE].update(api_token="x"), lambda s: s.update(note="sk-" + "a1b2" * 6)):
        before = (home / "revenue.yaml").read_text()
        with pytest.raises(Refused, match="hold secrets|hold a key"):
            change(home, bad)
        (home / "revenue.yaml").write_text(before)


@pytest.mark.parametrize("url", ["https://[x.example/a", "https://", "https://nodots/a"])
def test_a_broken_link_is_refused_before_anything_is_saved(env, url):
    _, book, state = env
    a = account(); a["evidence"][1]["url"] = url
    with pytest.raises(Refused, match="not a working web address"):
        go(book.load(state, [a]))
    assert book.rank() == []


def test_only_deals_that_passed_the_gates_are_revenue(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(state.set_deal(sam.id, value=50000)); go(state.set_stage(sam.id, "won", by="agent", reason="x", manual=True))
    assert go(book.summary(state))["results"]["won_value"] == 0 and all(not r["won"] for r in go(book.report(state)).values())


# ── fifth review, 23 December 2026 ──

def test_names_with_accents_are_the_same_person(three):
    _, spaces = three
    for n in ("esgweise", "riskweise"):
        book, state = spaces[n]; s = book.settings
        a = account("Accent Example", "accent.example.com", segment=next(iter(s["segments"])), evidence=[ev("profile", "X.", "accent.example.com")])
        a["buyers"] = [{**a["buyers"][0], "first_name": "Élodie", "last_name": "Ömer", "email": f"{n}@accent.example.com", "role": "champion"}]
        go(book.load(state, [a])); go(book.load(state, [a]))          # known as themselves the second time
        assert len(people(book, state, "Accent Example")) == 1
    with sqlite3.connect(spaces["riskweise"][1].db_path) as c:
        c.execute("UPDATE prospects SET status = 'opted_out' WHERE email = 'riskweise@accent.example.com'")
    assert spaces["esgweise"][0].opted_out("accent.example.com", "esgweise@accent.example.com", "ÉLODIE", "ömer") == "riskweise"


def test_people_without_names_are_not_each_other(three):
    _, spaces = three
    book, state = spaces["riskweise"]
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO prospects (id, email, status, company_id) SELECT 'i', 'info@shared.example.com', 'opted_out', id FROM companies WHERE domain = 'shared.example.com'")
        c.execute("INSERT INTO prospects (id, first_name, last_name, email, status) VALUES ('j', 'Pat', 'Lee', 'pat@nowhere.example.com', 'opted_out')")
    mine = spaces["esgweise"][0]
    assert mine.opted_out("shared.example.com", "sales@shared.example.com") == "" and mine.opted_out("", "pat@else.example.com", "Pat", "Lee") == ""
    assert mine.opted_out("shared.example.com", "INFO@shared.example.com") == "riskweise"


def test_the_line_todo_prints_records_the_founders_approval(env):
    home, book, state = env
    go(book.load(state, [account()]))
    line = next(x for x in go(book.todo(state)) if "founder_approved: " in x); line = line[line.index("founder_approved: "):]
    s = yaml.safe_load((home / "revenue.yaml").read_text()); s["services"][CLIMATE].pop("founder_approved")
    text = yaml.safe_dump(s, sort_keys=False, allow_unicode=True, width=10**6); head = f"  {CLIMATE}:\n"; assert head in text
    (home / "revenue.yaml").write_text(text.replace(head, head + "    " + line + "\n"))
    assert build(Book(home), state)[0]["campaign"]["founder_approved_offer"]
    (home / "revenue.yaml").write_text(text.replace(head, head + "    founder_approved: a review What it gives them: a list\n"))
    with pytest.raises(Refused, match="can't be read .line"):
        Book(home)


def test_a_colleague_waits_while_any_introduction_is_open(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    go(book.intro(state, who["Sam"].id, "asked", "Dana", "", TODAY, BY)); go(book.intro(state, who["Sam"].id, "declined", "Omar", "no", "", BY))
    assert "a colleague" in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)
    assert any("via Dana is at 'asked'" in x for x in go(book.todo(state))) and "Dana" in build(book, state)[0]["checks"]["route"]["note"]


def test_a_win_needs_a_value_given_here(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, "proposal", None, "", BY, "scope")); go(state.set_deal(sam.id, value=50000))
    with pytest.raises(Refused, match="needs its value"):
        go(book.deal(state, sam.id, "won", None, "", BY, "signed"))


# ── sixth review, 23 December 2026 ──

def ready(env):
    """An approved, cleared account whose first emails are written."""
    home, book, state = env
    go(book.load(state, [account()])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state)
    go(write_campaign(home, state))
    return home, book, state, [i for i in go(state.get_outbox()) if i["kind"] == "sequence"]


def test_emails_that_must_wait_do_not_block_the_others(env, monkeypatch):
    home, book, state, items = ready(env)
    first = next(i for i in items if i["step"] == 1)
    monkeypatch.setattr(plugin.approval, "problem", lambda b, i, c: ("", "") if i["id"] == first["id"] else ("hold", "waits"))
    with sqlite3.connect(state.db_path) as c:
        for n in range(30):
            c.execute("INSERT INTO prospects (id, first_name, email, email_status, email_verified, status) VALUES (?, 'A', ?, 'verified', 1, 'queued')", (f"w{n}", f"w{n}@w{n}.example.com"))
            c.execute("INSERT INTO outbox (id, prospect_id, campaign_id, step, to_email, subject, body, send_at, status, kind, provider) VALUES (?,?,?,1,?,'s','b','2025-01-01T00:00:00','approved','sequence','smtp')",
                      (f"w{n}", f"w{n}", f"c{n}", f"w{n}@w{n}.example.com"))
        c.execute("UPDATE outbox SET status = 'approved', send_at = '2025-01-02T00:00:00' WHERE id = ?", (first["id"],))
    box = Mailbox(); s = sender(home, state, box)
    for _ in range(5):
        go(s._drain_due())
    assert [to for to, *_ in box.sent] == [f"sam@{D}"]


def test_an_offer_set_in_sellbird_itself_stops_writing_and_sending(env):
    home, book, state = env
    go(book.load(state, [account()])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state)
    sam = people(book, state)["Sam"]
    assert book.cold_verdict(sam.company_id, sam.id) == ""
    text = (home / "sellbird.yaml").read_text(); line = next(x for x in text.splitlines() if x.strip().startswith("entry:"))
    (home / "sellbird.local.yaml").write_text(text.replace(line, '    entry: "a FREE FULL AUDIT nobody approved"'))
    assert "'Your offer'" in book.cold_verdict(sam.company_id, sam.id)
    go(write_campaign(home, state)); assert go(state.get_outbox()) == []
    (home / "sellbird.local.yaml").unlink(); go(write_campaign(home, state)); assert go(state.get_outbox())


@pytest.mark.parametrize("how", ["offer", "reject"])
def test_a_cancelled_first_email_is_written_again(env, how):
    home, book, state, items = ready(env)
    if how == "offer":
        s = yaml.safe_load((home / "revenue.yaml").read_text()); s["services"][CLIMATE]["outcome"] = "a different list"
        s["services"][CLIMATE]["founder_approved"] = offer_text(s["services"][CLIMATE]); (home / "revenue.yaml").write_text(yaml.safe_dump(s))
        with sqlite3.connect(state.db_path) as c:
            c.execute("UPDATE campaigns SET created_at = '2026-01-01T00:00:00'")
    else:
        go(plugin.approval.reject(book, state, next(i["id"] for i in items if i["step"] == 1), BY))
    go(write_campaign(home, state)); old = {i["id"] for i in items}
    now_ = go(state.get_outbox())
    assert not [i for i in now_ if i["id"] in old and i["status"] in ("pending_review", "approved")]
    assert [i for i in now_ if i["id"] not in old and i["step"] == 1 and i["status"] == "pending_review"]


@pytest.mark.parametrize("words", [["sending", "--", "resume"], ["--", "sending", "resume"], ["social", "--", "approve", "x"], ["social", "--", "on", "x"], ["outbox", "--", "--approve", "x"]])
def test_a_script_cannot_reword_kumars_decisions(env, words):
    home, _, state = env
    go(state.set_setting("sending_paused", "stay paused"))
    r = subprocess.run([str(ROOT / "engine" / "rev"), "esgweise", *words], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(home.parent)})
    assert r.returncode in (1, 2) and ("decision" in r.stdout or "right after" in r.stdout or "passphrase" in r.stdout), r.stdout + r.stderr
    assert go(state.get_setting("sending_paused")) == "stay paused"


def test_someone_sellbird_already_knows_joins_the_account(env):
    _, book, state = env
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO prospects (id, first_name, last_name, email, email_status, status, source) VALUES ('imp', 'Sam', 'Rivers', ?, 'verified', 'new', 'import')", (f"sam@{D}",))
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]
    assert (sam.id, sam.email_status) == ("imp", "verified") and len(people(book, state)) == 2
    a = account("Second Example", "second.example.com"); a["buyers"] = [{**a["buyers"][0], "email": f"sam@{D}"}]
    with pytest.raises(Refused, match="changed employer"):
        go(book.load(state, [a]))


def test_an_email_is_stopped_when_its_facts_are_withdrawn(env):
    home, book, state = env
    trigger = ev("trigger", "A new rule applies from January.", D); trigger["due"] = SOON
    a = account(); a["evidence"].append(trigger)
    go(book.load(state, [a])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    with sqlite3.connect(book.path) as c:
        if book.rows("SELECT 1 FROM sqlite_master WHERE name = 'facts'"):
            c.execute("UPDATE facts SET since = '2026-01-01T00:00:00'")
        c.execute("UPDATE offers SET at = '2026-01-01T00:00:00'")
    item = {"campaign_id": "", "created_at": "2026-06-01T00:00:00"}
    assert book.offer_changed(sam.company_id, item) == ""
    with sqlite3.connect(book.path) as c:                               # out of date before anything is reloaded
        c.execute("UPDATE evidence SET due = ? WHERE kind = 'trigger'", (PAST,))
    assert "no longer stands" in book.offer_changed(sam.company_id, item)
    go(book.load(state, [account()]))
    assert "no longer stands" in book.offer_changed(sam.company_id, item)
    assert book.offer_changed(sam.company_id, {"campaign_id": "", "created_at": "2099-01-01T00:00:00"}) == ""


def test_an_introduction_counts_after_the_person_leaves_the_file(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    go(book.intro(state, who["Sam"].id, "introduced", "Dana", "They spoke.", "", BY))
    a = account(); a["buyers"] = a["buyers"][1:]; go(book.load(state, [a]))
    assert "a colleague" in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)


def test_a_missing_package_is_named(env, monkeypatch):
    import importlib.util
    _, book, state = env
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: None if n == "cryptography" else real(n, *a))
    with pytest.raises(Refused, match="pip install cryptography"):
        plugin.approval.create(book.home, BY, "long enough phrase")
    assert "Requires-Dist: cryptography" in (ROOT / "engine/revenue_engine-0.1.dist-info/METADATA").read_text()


def test_todo_reads_the_settings_the_sender_reads(env, monkeypatch):
    home, book, state = env
    (home / "sellbird.local.yaml").write_text((home / "sellbird.yaml").read_text()); seen = []
    import sellbird.config as config
    real = config.load_config
    monkeypatch.setattr(config, "load_config", lambda p="": seen.append(str(p)) or real(p))
    go(book.todo(state)); assert seen and all(x.endswith("sellbird.local.yaml") for x in seen)


def test_a_website_must_be_one(env):
    _, book, state = env
    for bad in ("https://", "unknown", "a b.com", "http://.com"):
        with pytest.raises(Refused, match="website"):
            book.check(account(domain=D) | {"domain": bad})
    for same in (f"{D}:443", f"https://www.{D}/x?utm=1", f"{D}?utm=1", f"{D}#top", f"{D}."):
        assert book.check(account() | {"domain": same})["domain"] == D


def test_a_buyer_listed_twice_is_refused(env):
    _, book, state = env
    a = account(); a["buyers"].append({**a["buyers"][1], "first_name": "LEE", "title": "Chief Executive Officer"})
    with pytest.raises(Refused, match="listed twice"):
        go(book.load(state, [a]))


def test_a_lost_deal_is_not_an_open_proposal(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, "proposal", 1000, "", BY, "scope"))
    assert go(book.summary(state))["proposals"]
    go(state.set_stage(sam.id, "lost", by=BY, reason="x", manual=True))
    assert go(book.summary(state))["proposals"] == []


def test_changed_facts_never_restart_someone_already_emailed(env):
    home, book, state, items = ready(env)
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET status = 'sent', sent_at = '2026-06-01T00:00:00' WHERE id = ?", (next(i["id"] for i in items if i["step"] == 1),))
    a = account(); a["evidence"][1]["claim"] = "The 2025 report says a climate risk plan is finished."
    go(book.load(state, [a])); go(write_campaign(home, state)); now_ = go(state.get_outbox())
    assert sorted(i["status"] for i in now_) == sorted(["sent"] + ["cancelled"] * (len(items) - 1))
    assert people(book, state)["Sam"].status == "queued"


# ── seventh review, 23 December 2026 ──

def drafts(state):
    return [i for i in go(state.get_outbox()) if i["kind"] == "sequence" and i["status"] in ("pending_review", "approved")]


@pytest.mark.parametrize("how", ["introduced", "rejected lead", "later"])
def test_nobody_we_already_talk_to_gets_a_new_cold_email(env, how):
    home, book, state, _ = ready(env); sam = people(book, state)["Sam"]
    if how == "introduced":
        go(book.intro(state, sam.id, "introduced", "Dana", "They spoke.", "", BY))
    elif how == "later":
        go(book.later(state, sam.id, SOON, "budget", BY))
    else:
        go(book.qualify(state, sam.id, {"reason": "too small"}, "rejected", BY))
    go(write_campaign(home, state)); go(write_campaign(home, state))
    assert drafts(state) == []


def test_a_corrected_address_gets_a_new_email(env):
    home, book, state, items = ready(env)
    a = account(); a["buyers"][0]["email"] = f"s.rivers@{D}"
    go(book.load(state, [a])); assert drafts(state) == []
    go(verify(state, f"s.rivers@{D}")); go(write_campaign(home, state))
    assert drafts(state) and {i["to_email"] for i in drafts(state)} == {f"s.rivers@{D}"}


def test_a_do_not_contact_list_counts_before_its_workspace_ever_ran(env):
    home, book, _ = env
    new = home.parent / "riskweise"; new.mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (new / f).write_text((ROOT / "workspaces" / "riskweise" / f).read_text())
    assert book.opted_out(D) == ""
    from revenue_engine.isolate import _config_guard
    _config_guard(); s = yaml.safe_load((new / "sellbird.yaml").read_text())
    s.setdefault("compliance", {})["do_not_contact"] = [D]; (new / "sellbird.local.yaml").write_text(yaml.safe_dump(s))
    from sellbird.config import do_not_contact_from_file
    assert do_not_contact_from_file(new / "sellbird.local.yaml") == [D]
    assert book.opted_out(D) == "riskweise"


def test_only_harmless_commands_run_without_a_person(env):
    home, _, state = env
    go(state.add_suppression("domain", "shut.example.com", "manual", source="cli"))
    one = go(state.list_suppressions(limit=5))[0]["id"]
    def run(*words):
        return subprocess.run([str(ROOT / "engine" / "rev"), "esgweise", *words], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(home.parent)})
    for words in (["suppressions", "remove", str(one)], ["suppressions", "--", "remove", str(one)], ["signals", "--confirm", "all"], ["discover"], ["discover", "--provider", "serper"],
                  ["dashboard"], ["dashboard", "--url"], ["gmail", "auth"], ["something-new"],
                  ["reports"], ["postmaster", "x"], ["introduce", "x"], ["intelligence"], ["candidates-export"]):      # only start like one of ours
        r = run(*words); assert r.returncode == 1 and "your decision" in r.stdout, (words, r.stdout, r.stderr)
    assert go(state.list_suppressions(limit=5))
    for words in (["suppressions"], ["sending"], ["status"], ["signals"], ["sending", "pause"]):
        r = run(*words); assert r.returncode == 0, (words, r.stdout, r.stderr)


def test_people_nobody_may_write_to_do_not_stop_the_search_for_companies(env):
    home, book, state, _ = ready(env)
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO prospects (id, first_name, email, email_status, email_verified, status) VALUES ('pat', 'Pat', 'pat@else.example.com', 'verified', 1, 'new')")
    go(write_campaign(home, state))
    assert go(state.count_writable_prospects()) == 0


def test_a_corrected_profile_reaches_the_writer(env):
    home, book, state, _ = ready(env)
    a = account(); a["evidence"][0]["claim"] = "Runs car parks."
    go(book.load(state, [a])); assert drafts(state) == []
    sam = people(book, state)["Sam"]
    assert go(state.get_company(sam.company_id)).description == "Runs car parks."
    brain = go(write_campaign(home, state)); assert any("Runs car parks." in p for p in brain.prompts) and not any("toll roads" in p for p in brain.prompts)


def test_a_rejected_first_email_leaves_no_draft_campaign_behind(env):
    home, book, state, _ = ready(env); sam = people(book, state)["Sam"]
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE campaigns SET status = 'draft'")
    go(plugin.approval.reject(book, state, next(i["id"] for i in drafts(state) if i["step"] == 1), BY))
    assert not [c for c in go(state.get_campaigns_by_status("draft")) if sam.id in c.prospect_ids]


def test_sellbird_from_a_zip_brings_nothing(tmp_path):
    from revenue_engine.isolate import shipped_files
    (tmp_path / "sellbird").mkdir()
    with pytest.raises(RuntimeError, match="git clone"):
        shipped_files(tmp_path)


def test_rejecting_a_target_withdraws_its_drafts(env):
    home, book, state, _ = ready(env); cid = people(book, state)["Sam"].company_id
    assert drafts(state)
    go(book.decide_target(state, cid, "rejected", "conflict", BY)); assert drafts(state) == []
    go(write_campaign(home, state)); assert drafts(state) == []
    go(book.decide_target(state, cid, "approved", "cleared", BY)); go(write_campaign(home, state)); assert drafts(state)


def test_a_value_on_a_lost_deal_is_never_revenue(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, "lost", 50000, "", BY))
    assert book.agreed_value(sam.id) == 0
    with pytest.raises(Refused, match="needs its value"):
        go(book.deal(state, sam.id, "won", None, "", BY, "Signed"))
    with pytest.raises(Refused, match="above 0"):
        go(book.deal(state, sam.id, "lost", -5, "", BY))


# ── eighth review, 23 December 2026 ──

def test_naming_the_introducer_never_undoes_an_introduction(env, monkeypatch):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.intro(state, sam.id, "agreed", "Ana", "", TODAY, BY))
    def run(*words):
        import argparse
        parser = argparse.ArgumentParser(); do = plugin.configure(parser); do(parser.parse_args(["intro", "Sam", *words]))
    monkeypatch.setattr("sellbird.state.StateManager.__init__", lambda self, *a, _r=type(state).__init__: _r(self, str(home / "data" / "sellbird.db")))
    for words in (["--via", "Ana"], ["to_ask", "--via", "Ana"], ["--follow-up", SOON], ["--outcome", "x"]):
        with pytest.raises(SystemExit):
            run(*words)
    assert book.intro_of(sam.id)["decision"] == "agreed" and "Ana" in book.cold_verdict(sam.company_id, sam.id)
    run()                                                               # looking still works
    run("--via", "Omar"); assert book.intro_of(sam.id)["decision"] == "agreed"


def test_an_email_that_may_have_gone_out_is_not_written_again(env):
    from sellbird.state import MAYBE_SENT_PREFIX
    home, book, state, items = ready(env)
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET status = 'failed', error = ? WHERE id = ?", (MAYBE_SENT_PREFIX + "timeout", next(i["id"] for i in items if i["step"] == 1)))
    a = account(); a["evidence"][1]["claim"] = "The 2025 report says a climate risk plan is finished."
    go(book.load(state, [a])); go(write_campaign(home, state))
    assert drafts(state) == [] and people(book, state)["Sam"].status == "queued"


def test_a_contact_saved_twice_is_refused_before_anything_changes(env):
    _, book, state = env
    a = account(); a["buyers"][0].pop("email"); go(book.load(state, [a]))
    with sqlite3.connect(state.db_path) as c:
        c.execute("INSERT INTO prospects (id, first_name, last_name, email, status, source) VALUES ('imp', 'Sam', 'Rivers', ?, 'new', 'import')", (f"sam@{D}",))
    with pytest.raises(Refused, match="has them twice"):
        go(book.load(state, [account(country="QA")]))
    assert book.rows("SELECT country FROM accounts")[0]["country"] == "AE"


def test_a_meeting_ends_the_wait(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.later(state, sam.id, SOON, "travelling", BY)); go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY))
    assert any("After Sam Rivers's meeting" in x for x in go(book.todo(state))) and any(x.split("  ")[1].startswith("meeting: booked") for x in go(book.history(state)))


@pytest.mark.parametrize("how, call, buyers", [("later", "in hand", ""), ("rejected", "qualified", "Lee"), ("won", "in hand", ""), ("lost", "qualified", "Lee")])
def test_intel_knows_what_already_happened(env, how, call, buyers):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]
    before = build(book, state)[0]; assert before["call"] == "qualified" and len(before["campaign"]["write_to"]) == 2
    if how == "later":
        go(book.later(state, sam.id, SOON, "budget", BY))
    elif how == "rejected":
        go(book.qualify(state, sam.id, {"reason": "wrong role"}, "rejected", BY))
    else:
        go(state.set_stage(sam.id, how, by=BY, reason="x", manual=True))
    r = build(book, state)[0]
    assert r["call"] == call and r["so_far"][0].startswith("Sam Rivers: ") and (r["campaign"]["write_to"][0].split()[0] == buyers if buyers else r["campaign"]["write_to"] == "no evidence available")


def test_a_rejected_contact_does_not_close_the_account(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.qualify(state, sam.id, {"reason": "wrong role"}, "rejected", BY))
    assert "nothing new" not in go(book.summary(state))["accounts"][0]["waiting"]
    go(book.qualify(state, people(book, state)["Lee"].id, {"reason": "left"}, "rejected", BY))
    assert go(book.summary(state))["accounts"][0]["waiting"] == "a confirmed contact"


# ── ninth review, 23 December 2026 ──

def test_people_come_back_when_an_introduction_falls_through(env):
    home, book, state, _ = ready(env); sam = people(book, state)["Sam"]
    with sqlite3.connect(state.db_path) as c:
        c.execute("DELETE FROM outbox"); c.execute("UPDATE prospects SET status = 'new'")
    go(book.intro(state, sam.id, "asked", "Dana", "", TODAY, BY)); go(book.before_writing(state))
    assert go(state.count_writable_prospects()) == 0
    go(book.intro(state, sam.id, "declined", "Dana", "too busy", "", BY))
    assert go(state.count_writable_prospects()) == 1


def test_a_corrected_address_after_a_bounce_gets_an_email(env):
    home, book, state, items = ready(env)
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET status = CASE step WHEN 1 THEN 'sent' ELSE 'cancelled' END"); c.execute("UPDATE prospects SET status = 'contacted', email_status = 'invalid' WHERE first_name = 'Sam'")
    a = account(); a["buyers"][0]["email"] = f"s.rivers@{D}"
    go(book.load(state, [a])); go(verify(state, f"s.rivers@{D}")); go(write_campaign(home, state))
    assert {i["to_email"] for i in drafts(state)} == {f"s.rivers@{D}"}


def test_a_fact_withdrawn_while_the_email_is_written_stops_it(env, monkeypatch):
    home, book, state = env
    go(book.load(state, [account()])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state)
    done = []
    from sellbird.agents.writer import Writer
    plain = Writer._group_prospects
    def meanwhile(self, prospects):             # another terminal, after the Writer read its facts
        if not done:
            done.append(1)
            with sqlite3.connect(book.path) as c:
                c.execute("UPDATE facts SET since = '2026-01-01T00:00:00', gone = '2099-01-01T00:00:00'")
        return plain(self, prospects)
    monkeypatch.setattr(Writer, "_group_prospects", meanwhile)
    go(write_campaign(home, state)); assert done and drafts(state) == []
    assert people(book, state)["Sam"].status == "new"


def test_an_interrupted_setup_leaves_nothing_foreign(tmp_path, monkeypatch):
    import sellbird.home as h
    from revenue_engine import isolate
    src, home = tmp_path / "s", tmp_path / "one"; (src / "skills").mkdir(parents=True); (src / "sellbird").mkdir(); home.mkdir()
    for f in ("a.md", "b.md"):
        (src / "skills" / f).write_text("shipped")
    g = ["git", "-C", str(src), "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run([*g, "init", "-q"], check=True); subprocess.run([*g, "add", "."], check=True); subprocess.run([*g, "commit", "-qm", "x"], check=True)
    for f in ("a.md", "b.md"):
        (src / "skills" / f).write_text("another business")
    monkeypatch.setattr(h, "seed_home", h.seed_home); isolate._seed_only_shipped()
    real = subprocess.run
    def stop(cmd, *a, **k):
        if "show" in cmd:
            raise KeyboardInterrupt
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", stop)
    with pytest.raises(KeyboardInterrupt):
        h.seed_home(home, src)
    assert not [f for f in home.rglob("*") if f.is_file()]
    monkeypatch.setattr(subprocess, "run", real); h.seed_home(home, src)
    assert {f.read_text() for f in (home / "skills").iterdir()} == {"shipped"}


def test_intel_gives_the_reason_for_someone_still_free(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    for name, other in (("Sam", "Lee"), ("Lee", "Sam")):
        with sqlite3.connect(book.path) as c:
            c.execute("DELETE FROM decisions WHERE gate = 'lead'")
        go(book.qualify(state, who[name].id, {"reason": "wrong role"}, "rejected", BY)); c_ = build(book, state)[0]["campaign"]
        assert c_["write_to"][0].startswith(other) and "already a lead" not in c_["why_blocked"]


def test_checking_addresses_costs_money_so_it_needs_a_person(env, tmp_path):
    home, _, state = env
    f = tmp_path / "p.csv"; f.write_text("email\npat@else.example.com\n")
    def run(*words):
        return subprocess.run([str(ROOT / "engine" / "rev"), "esgweise", *words], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(home.parent)})
    for words in (["import", str(f)], ["run"]):
        r = run(*words); assert r.returncode == 1 and "your decision" in r.stdout, (words, r.stdout, r.stderr)
    r = run("import", str(f), "--no-check"); assert r.returncode == 0, r.stdout + r.stderr


def test_the_pilot_covers_every_workspace_there_is():
    from revenue_engine import pilot
    text = (ROOT / "engine/revenue_engine/pilot.py").read_text()
    assert "in VALUE" not in text and len({pilot.value(w) for w in ("esgweise", "riskweise", "training", "newco", "another")}) == 5


@pytest.mark.parametrize("key", ["scale", "tiers"])
def test_a_missing_setting_is_named(env, key):
    home, *_ = env
    with pytest.raises(Refused, match=f"no '{key}'"):
        change(home, lambda s: s.pop(key))


# ── tenth review, 23 December 2026 ──

@pytest.mark.parametrize("stage, key", [("proposal", "open_value"), ("won", "won_value")])
def test_another_meeting_keeps_the_deal(env, stage, key):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; reply(state, sam.id)
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, stage, 50000, "", BY, "Signed"))
    go(book.meeting(state, sam.id, f"{SOON}T15:00+04:00", BY))
    assert go(book.summary(state))["results"][key] == 50000


def test_a_second_hand_or_old_profile_is_never_the_companys_own_words(env):
    home, book, state = env
    a = account(); a["evidence"] += [{**ev("profile", "Is up for sale.", D), "url": "https://news.example.net/x"},
                                     {**ev("profile", "Has two boats.", D), "as_of": (date.today() - timedelta(days=500)).isoformat()}]
    go(book.load(state, [a])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state)
    brain = go(write_campaign(home, state)); told = " ".join(brain.prompts)
    assert "Runs toll roads." in told and "up for sale" not in told and "two boats" not in told
    with sqlite3.connect(book.path) as c:
        c.execute("UPDATE evidence SET as_of = '2020-01-01' WHERE claim = 'Runs toll roads.'")
    go(book.before_writing(state))
    assert go(state.get_company(people(book, state)["Sam"].company_id)).description == ""


def test_a_lost_deal_frees_the_colleagues(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    go(book.intro(state, who["Sam"].id, "introduced", "Dana", "They spoke.", "", BY))
    go(book.qualify(state, who["Sam"].id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY))
    assert "a colleague" in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)
    go(book.deal(state, who["Sam"].id, "lost", None, "", BY))
    assert book.cold_verdict(who["Lee"].company_id, who["Lee"].id) == ""
    assert go(state.get_prospect(who["Lee"].id)).score > 0 and "Sam" not in str(build(book, state)[0]["campaign"]["write_to"])
    assert "already a lead" in book.cold_verdict(who["Sam"].company_id, who["Sam"].id)


def test_every_cycle_brings_back_people_who_may_be_written_to(env):
    from sellbird.extensions import run_tick_steps
    home, book, state = env
    go(book.load(state, [account()])); go(verify(state, f"sam@{D}")); book = clear(home); approved(book, state)
    text = (home / "sellbird.yaml").read_text(); line = next(x for x in text.splitlines() if x.strip().startswith("entry:"))
    (home / "sellbird.local.yaml").write_text(text.replace(line, '    entry: "something else"')); go(run_tick_steps(None, state))
    assert go(state.count_writable_prospects()) == 0
    (home / "sellbird.local.yaml").unlink(); go(run_tick_steps(None, state))
    assert go(state.count_writable_prospects()) == 1


def test_an_email_sent_by_hand_counts_for_the_sister_workspaces(three):
    _, spaces = three
    book, state = spaces["riskweise"]; mine = spaces["esgweise"][0]
    p = next(iter(people(book, state, "Shared Example").values()))
    assert mine.elsewhere("x@shared.example.com", "shared.example.com") == ("", "")
    go(state.set_setting("manual_send:" + p.id, "queued"))
    assert mine.elsewhere("x@shared.example.com", "shared.example.com")[0] == "wait"
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE settings SET updated_at = '2020-01-01 00:00:00' WHERE key LIKE 'manual_send:%'")
    assert mine.elsewhere("x@shared.example.com", "shared.example.com") == ("", "")


def test_a_no_counts_after_an_earlier_bounce(three):
    _, spaces = three
    state, mine = spaces["riskweise"][1], spaces["esgweise"][0]
    go(state.add_suppression("address", "pat@shared.example.com", "bounced", source="bounce")); assert mine.opted_out("shared.example.com", "pat@shared.example.com") == ""
    go(state.add_suppression("address", "Pat@shared.example.com", "manual", source="cli"))
    assert mine.opted_out("shared.example.com", "pat@shared.example.com") == "riskweise"
    go(state.add_suppression("address", "pat@shared.example.com", "bounced", source="bounce")); assert mine.opted_out("shared.example.com", "pat@shared.example.com") == "riskweise"


# ── eleventh review, 23 December 2026 ──

def test_an_address_added_while_sellbird_runs_goes_out_as_signed(env):
    from test_workflow import sign
    home, book, state, items = ready(env)
    first = next(i for i in items if i["step"] == 1); box = Mailbox(); s = sender(home, state, box)        # already running
    from revenue_engine.isolate import _config_guard
    _config_guard(); c = yaml.safe_load((home / "sellbird.yaml").read_text()); c.setdefault("compliance", {})["postal_address"] = "1 Example Street"
    (home / "sellbird.yaml").write_text(yaml.safe_dump(c, sort_keys=False)); go(sign(home, state, first["id"]))
    with sqlite3.connect(state.db_path) as db:
        db.execute("UPDATE outbox SET send_at = '2025-01-01T00:00:00' WHERE id = ?", (first["id"],))
    go(s._drain_due())
    assert len(box.sent) == 1 and "1 Example Street" in box.sent[0][2]


@pytest.mark.parametrize("status, error", [("failed", True), ("sending", False)])
def test_an_uncertain_send_counts_for_the_sister_workspaces(three, status, error):
    from sellbird.state import MAYBE_SENT_PREFIX
    _, spaces = three
    book, state = spaces["riskweise"]; mine = spaces["esgweise"][0]; p = next(iter(people(book, state, "Shared Example").values()))
    item, = queue(state, p.id, status=status)
    go(state.update_outbox_item(item, error=(MAYBE_SENT_PREFIX + "send error") if error else ""))
    assert mine.elsewhere("x@shared.example.com", "shared.example.com")[0] == "wait"
    go(state.update_outbox_item(item, status="failed", error="recipient refused"))
    assert mine.elsewhere("x@shared.example.com", "shared.example.com") == ("", "")


def test_not_now_from_one_person_pauses_the_company(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state)
    go(book.later(state, who["Sam"].id, SOON, "budget", BY))
    assert SOON in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)
    go(book.qualify(state, who["Sam"].id, {"reason": "wrong role"}, "rejected", BY))
    assert book.cold_verdict(who["Lee"].company_id, who["Lee"].id) == ""


@pytest.mark.parametrize("one, two", [("Example Bank KSCP", "Example Bank"), ("Al-Noor Example", "Al Noor Example"), ("Example P.J.S.C.", "Example JSC")])
def test_one_company_under_two_spellings_is_refused(env, one, two):
    _, book, state = env
    go(book.load(state, [account(one, "a.example.com")]))
    with pytest.raises(Refused, match="share a name or a website"):
        go(book.load(state, [account(two, "b.example.org")]))


@pytest.mark.parametrize("text", ["", "name: x", "- just text", "a: [", None])
def test_a_bad_research_file_is_named(tmp_path, text):
    f = tmp_path / "research.yaml"
    if text is not None:
        f.write_text(text)
    with pytest.raises(Refused, match="research.yaml"):
        plugin._read_list(str(f))


# ── twelfth review, 23 December 2026 ──

def say(state, pid, *texts):
    """What this person has written, in full, in one conversation."""
    with sqlite3.connect(state.db_path) as c:
        c.execute("DELETE FROM conversations WHERE prospect_id = ?", (pid,))
    if texts:
        reply(state, pid, texts[0])
        with sqlite3.connect(state.db_path) as c:
            c.execute("UPDATE conversations SET thread_json = ? WHERE prospect_id = ?", (json.dumps([{"sender": "prospect", "content": t} for t in texts]), pid))


def test_a_reply_shows_even_when_an_introducer_was_noted(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]
    go(book.intro(state, sam.id, "to_ask", "Dana", "", "", BY)); say(state, sam.id, "yes, call me")
    assert "Sam Rivers replied" in str(go(book.todo(state)))


def test_noting_an_introducer_keeps_the_promised_date(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.later(state, sam.id, TODAY, "budget", BY)); go(book.intro(state, sam.id, "to_ask", "Dana", "", "", BY))
    assert "Time to go back to Sam" in str(go(book.todo(state)))
    go(book.intro(state, sam.id, "introduced", "Dana", "They spoke.", "", BY)); assert "Time to go back" not in str(go(book.todo(state)))


@pytest.mark.parametrize("how", ["rejected", "lost"])
def test_someone_closed_who_writes_again_is_shown(env, how):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; say(state, sam.id, "Tell me more.")
    ok = {q: "x" for q in book.settings["qualification"]}
    if how == "rejected":
        go(book.qualify(state, sam.id, {"reason": "no budget"}, "rejected", BY))
    else:
        go(book.qualify(state, sam.id, ok, "qualified", BY)); go(book.deal(state, sam.id, "lost", None, "", BY))
    assert "Sam" not in str(go(book.todo(state))) and go(book.standing(state, sam.id))[0] == "over"
    say(state, sam.id, "Tell me more.", "We have budget now.")
    assert "wrote again" in str(go(book.todo(state))) and go(book.standing(state, sam.id))[0] == "in hand"
    go(book.qualify(state, sam.id, ok, "qualified", BY)); t = str(go(book.todo(state)))
    assert "wrote again" not in t and "Ask the founder about Sam" in t


def test_introductions_show_only_what_the_founder_agreed(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.intro(state, sam.id, "introduced", "Dana", "They spoke.", "", BY))
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY))
    go(state.set_deal(sam.id, value=50000)); go(state.set_stage(sam.id, "won", by="you", reason="button", manual=True))
    line, = go(book.intros(state)); assert "Result: qualified" in line and "50000" not in line


def test_two_people_on_a_shared_mail_provider_are_not_one_company(three):
    _, spaces = three
    book, state = spaces["riskweise"]; mine = spaces["esgweise"][0]; p = next(iter(people(book, state, "Shared Example").values()))
    item, = queue(state, p.id, status="sent")
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET to_email = 'owner-a@gmail.com', sent_at = datetime('now') WHERE id = ?", (item,))
    assert mine.elsewhere("owner-b@gmail.com", "other.example.org") == ("", "")
    assert mine.elsewhere("owner-b@gmail.com", "shared.example.com")[0] == "wait"


def test_offers_hold_no_notes_to_ourselves():
    for f in (ROOT / "workspaces").glob("*/revenue.yaml"):
        for s in yaml.safe_load(f.read_text())["services"].values():
            assert ". " not in s["consideration"], s["consideration"]


@pytest.mark.parametrize("words", [["export", "--all"], ["companies"]])
def test_contact_lists_are_written_out_only_by_a_person(env, tmp_path, words):
    home, *_ = env
    out = tmp_path / "list.csv"
    r = subprocess.run([str(ROOT / "engine" / "rev"), "esgweise", *words, "--out", str(out)], capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "REV_WORKSPACES": str(home.parent)})
    assert r.returncode == 1 and "your decision" in r.stdout and not out.exists()


# ── thirteenth review, on the merged version ──

def to_proposal(book, state, value=1000):
    """Sam replied, was qualified, accepted and met, and has a proposal."""
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; say(state, sam.id, "Tell me more.")
    ok = {q: "x" for q in book.settings["qualification"]}
    go(book.qualify(state, sam.id, ok, "qualified", BY)); book.founder(sam.id, "accepted", "Tuesday", BY)
    go(book.meeting(state, sam.id, f"{SOON}T10:00+04:00", BY)); go(book.deal(state, sam.id, "proposal", value, "", BY, "scope"))
    return sam, ok


def reopen(book, state, sam, ok):
    """The deal is lost, they write again, and the lead is qualified and accepted a second time."""
    go(book.deal(state, sam.id, "lost", None, "", BY)); say(state, sam.id, "Tell me more.", "We have budget now.")
    go(book.qualify(state, sam.id, ok, "qualified", BY)); book.founder(sam.id, "accepted", "Thursday", BY)


def test_a_reopened_deal_needs_its_own_value(env):
    _, book, state = env
    sam, ok = to_proposal(book, state); reopen(book, state, sam, ok)
    assert book.agreed_value(sam.id) == 0
    go(book.meeting(state, sam.id, f"{SOON}T11:00+04:00", BY))
    with pytest.raises(Refused, match="needs its value"):
        go(book.deal(state, sam.id, "won", None, "", BY, "Signed"))
    go(book.deal(state, sam.id, "won", 2000, "", BY, "Signed"))
    assert go(book.summary(state))["results"]["won_value"] == 2000


def test_a_reopened_lead_needs_a_new_meeting(env):
    _, book, state = env
    sam, ok = to_proposal(book, state); reopen(book, state, sam, ok)
    assert any("Agree a time with Sam" in x for x in go(book.todo(state)))
    with pytest.raises(Refused, match="no meeting"):
        go(book.deal(state, sam.id, "proposal", 500, "", BY, "new scope"))
    go(book.meeting(state, sam.id, f"{SOON}T11:00+04:00", BY)); go(book.deal(state, sam.id, "proposal", 500, "", BY, "new scope"))
    assert go(book.summary(state))["results"]["open_value"] == 500


def test_a_lead_the_founder_declines_is_shown_until_it_is_closed(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); who = people(book, state); sam = who["Sam"]
    say(state, sam.id, "Tell me more.")
    go(book.qualify(state, sam.id, {q: "x" for q in book.settings["qualification"]}, "qualified", BY)); book.founder(sam.id, "declined", "not our work", BY)
    line = next(x for x in go(book.todo(state)) if "founder declined Sam Rivers" in x)
    assert 'qualify "Sam Rivers" rejected' in line and "a colleague" in book.cold_verdict(who["Lee"].company_id, who["Lee"].id)
    go(book.qualify(state, sam.id, {"reason": "the founder declined"}, "rejected", BY))
    assert "Sam Rivers" not in str(go(book.todo(state))) and book.cold_verdict(who["Lee"].company_id, who["Lee"].id) == ""


def test_the_next_step_of_an_introduction_never_goes_back(env):
    home, book, state = env
    go(book.load(state, [account()])); book = clear(home); approved(book, state); sam = people(book, state)["Sam"]
    go(book.intro(state, sam.id, "asked", "Dana", "", TODAY, BY))
    assert 'agreed --via "Dana" --follow-up' in next(x for x in go(book.todo(state)) if "via Dana is at 'asked'" in x)
    go(book.intro(state, sam.id, "agreed", "Dana", "", TODAY, BY))
    assert 'introduced --via "Dana" --outcome' in next(x for x in go(book.todo(state)) if "via Dana is at 'agreed'" in x)
    for back in ("asked", "to_ask"):
        with pytest.raises(Refused, match="already at 'agreed'"):
            go(book.intro(state, sam.id, back, "Dana", "", TODAY, BY))
    go(book.intro(state, sam.id, "agreed", "Dana", "", SOON, BY))          # a new date for the same step is fine
    assert book.intro_of(sam.id)["decision"] == "agreed" and book.intro_of(sam.id)["detail"]["follow_up"] == SOON


def test_a_buying_signal_that_has_gone_stale_is_said_to_be_missing(env):
    _, book, state = env
    a = account(); a["evidence"].append(ev("intent", "TENDER", D) | {"as_of": str(date.today() - timedelta(days=120))})
    go(book.load(state, [a])); r = build(book, state)[0]
    assert r["buying_intent"] == "no evidence available" and "buying intent: no evidence available" in r["not_known"]


@pytest.mark.parametrize("bad", [
    lambda s: s["countries"].update(AE="open"), lambda s: s.update(open_questions=["a question"]), lambda s: s.update(open_questions="a question"),
    lambda s: s.update(weights={"segment": 20, "country": 15, "need": 65}), lambda s: s.update(weights={"segment": "20", "country": 15, "need": 45, "scale": 20}),
    lambda s: s.update(tiers={"A": 75}), lambda s: s.update(segments=["Listed company"])])
def test_settings_of_the_wrong_shape_are_refused_in_words(env, bad):
    home, *_ = env
    with pytest.raises(Refused):
        change(home, bad)


def test_tiers_are_read_by_their_bar_not_their_order(env):
    home, book, state = env
    go(book.load(state, [account()])); assert book.rank()[0]["tier"] == "A"
    s = yaml.safe_load((home / "revenue.yaml").read_text()); s["tiers"] = dict(reversed(list(s["tiers"].items())))
    (home / "revenue.yaml").write_text(yaml.safe_dump(s, sort_keys=False))
    assert list(Book(home).settings["tiers"]) == ["B", "A"] and Book(home).rank()[0]["tier"] == "A"


def test_the_log_is_in_time_order_whatever_the_date_looks_like(env):
    _, book, state = env
    go(book.load(state, [account()])); sam = people(book, state)["Sam"]; item, = queue(state, sam.id)
    book.write("INSERT INTO decisions (prospect_id, gate, decision, detail, decided_by, at) VALUES (?, 'later', 'EARLIER', '{}', ?, '2026-06-01T09:00:00')", (sam.id, BY))
    with sqlite3.connect(state.db_path) as c:
        c.execute("UPDATE outbox SET updated_at = '2026-06-01 10:00:00' WHERE id = ?", (item,))
    lines = go(book.history(state))
    assert next(n for n, x in enumerate(lines) if "EARLIER" in x) < next(n for n, x in enumerate(lines) if "outbox:" in x)


@pytest.mark.parametrize("field, value", [("evidence", ["just text"]), ("evidence", {"kind": "profile"}), ("buyers", ["Sam Rivers"]),
                                          ("evidence", [ev("profile", "x", D) | {"claim": 5}])])
def test_a_research_entry_of_the_wrong_shape_is_refused_by_name(env, field, value):
    _, book, state = env
    with pytest.raises(Refused, match="Northwind"):
        go(book.load(state, [{**account(), field: value}]))
    assert book.rank() == []
