"""One test for each problem an outside code review found on 23 December 2026."""
import asyncio
import sqlite3
import subprocess
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import yaml
from test_intel import SOON, PAST, build, firm, three  # noqa: F401  (three is a fixture)
from test_workflow import BY, CLIMATE, GHG, ROOT, TODAY, Brain, account, clear, copy_of, env, ev, rev, verify, write_campaign  # noqa: F401

from revenue_engine import plugin
from revenue_engine.core import Book, Refused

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
    check = SimpleNamespace(item={"to_email": "e.b@shared.example.com"}, config=None, cold=True, prospect=p)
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
    go(book.load(state, [account()])); go(book.load(state, [account(domain=f"https://www.{D}/")]))
    assert len(book.rank()) == 1
    for bad in ([account("Another Firm", D)], [account("Bank Example", "b.example.com"), account("Finance Example", "www.b.example.com")]):
        with pytest.raises(Refused, match="not both"):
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
