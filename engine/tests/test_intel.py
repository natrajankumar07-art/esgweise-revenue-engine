"""Account intelligence and workspace separation, on invented companies."""
import asyncio
import json
import sqlite3
from datetime import date, timedelta

import pytest
import yaml
from test_workflow import BY, CLIMATE, ROOT, TODAY, account, copy_of, env, ev, rev  # noqa: F401  (env is a fixture)

from revenue_engine import intel
from revenue_engine.core import Book, Refused
from sellbird.state import StateManager

NAMES = ("esgweise", "riskweise", "training")
SOON, PAST = (str(date.today() + timedelta(days=n)) for n in (60, -3))
D = "northwind.example.com"


def build(book, state):
    return asyncio.run(intel.build(book, state))


def firm(n, *extra, need="stated_need", **kw):
    """An account that is fine except for what the test changes."""
    d = f"{n}.example.com"
    return account(f"{n.title()} Example", d, evidence=[ev(need, f"{n} need", d, CLIMATE), ev("scale", "Revenue of AED 900 million.", d, "large"), *extra], **kw)


@pytest.fixture
def three(tmp_path):
    """Each real configuration, with its own invented account and one company they share."""
    out = {}
    for n in NAMES:
        home = tmp_path / n; (home / "data").mkdir(parents=True)
        for f in ("revenue.yaml", "sellbird.yaml"):
            (home / f).write_text((ROOT / "workspaces" / n / f).read_text())
        state = StateManager(str(home / "data" / "sellbird.db")); asyncio.run(state.init_db())
        book = Book(home); s = book.settings
        def one(name, d):
            return {"name": name, "domain": d, "country": "AE", "segment": next(iter(s["segments"])),
                    "evidence": [ev("stated_need", f"{n} reason", d, next(iter(s["services"])))],
                    "buyers": [{"first_name": n.title(), "last_name": "Buyer", "title": s["roles"]["economic_buyer"][0], "url": f"https://{d}/team", "seen_on": TODAY, "as_of": TODAY}]}
        asyncio.run(book.load(state, [one(f"Only {n}", f"{n}.example.com"), one("Shared Example", "shared.example.com")]))
        out[n] = (book, state)
    return tmp_path, out


def test_each_workspace_sees_only_its_own_accounts_offers_and_people(three):
    _, spaces = three
    for n, (book, state) in spaces.items():
        recs = build(book, state)
        assert {r["workspace"] for r in recs} == {n} and {r["account"]["name"] for r in recs} == {f"Only {n}", "Shared Example"}
        assert {a["workspace"] for a in book.rows("SELECT workspace FROM accounts")} == {n}
        shared = next(r for r in recs if r["account"]["name"] == "Shared Example")
        assert shared["campaign"]["service"] in book.settings["services"] and shared["evidence"][0]["claim"] == f"{n} reason"
        text = json.dumps(recs).lower()
        for other in set(NAMES) - {n}:
            assert f"{other} reason" not in text and f"{other} buyer" not in text and f"only {other}" not in text
    # A decision in one business says nothing in the others.
    book, state = spaces["riskweise"]
    cid = next(a["company_id"] for a in book.rank() if a["name"] == "Shared Example")
    asyncio.run(book.decide_target(state, cid, "rejected", "conflict", BY))
    got = {n: next(r for r in build(*s) if r["account"]["name"] == "Shared Example")["call"] for n, s in spaces.items()}
    assert got["riskweise"] == "rejected" and "rejected" not in (got["esgweise"], got["training"])


def test_the_three_configurations_share_no_service_offer_or_segment_by_accident():
    s = {n: yaml.safe_load((ROOT / "workspaces" / n / "revenue.yaml").read_text()) for n in NAMES}
    for a, b in ((0, 1), (0, 2), (1, 2)):
        x, y = s[NAMES[a]], s[NAMES[b]]
        assert not set(x["services"]) & set(y["services"]) and not set(x["segments"]) & set(y["segments"])
        assert not {v["consideration"] for v in x["services"].values()} & {v["consideration"] for v in y["services"].values()}
    gcc = {"AE", "BH", "KW", "OM", "QA", "SA"}
    assert set(s["riskweise"]["countries"]) == gcc
    assert set(s["esgweise"]["countries"]) == set(s["training"]["countries"]) == gcc | {"IN"}


def test_settings_or_a_database_from_another_workspace_are_refused(three):
    root, spaces = three
    (root / "riskweise" / "revenue.yaml").write_text((root / "esgweise" / "revenue.yaml").read_text())
    with pytest.raises(Refused, match="belongs to workspace 'esgweise'"):
        Book(root / "riskweise")
    (root / "training" / "data" / "revenue.db").write_bytes((root / "esgweise" / "data" / "revenue.db").read_bytes())
    with pytest.raises(Refused, match="holds accounts of workspace 'esgweise'"):
        Book(root / "training")


def test_an_account_written_for_another_workspace_is_refused(three):
    _, spaces = three
    book, state = spaces["riskweise"]
    before = len(book.rank())
    with pytest.raises(Refused, match="not in this workspace"):
        asyncio.run(book.load(state, [account()]))                # an ESGweise segment
    with pytest.raises(Refused, match="name the service"):
        asyncio.run(book.load(state, [account(segment="Large bank")]))   # an ESGweise service
    assert len(book.rank()) == before


def test_secrets_in_settings_are_refused_and_private_questions_stay_beside_them(env):
    home, book, _ = env
    text = (home / "revenue.yaml").read_text()
    (home / "private.yaml").write_text("open_questions:\n  - {who: you, ask: 'A question naming someone'}\nprimary_sources: [files.example.com]\n")
    assert Book(home).quality("x.example.org", "https://files.example.com/a") == 1.0
    assert Book(home).settings["open_questions"][-1]["ask"] == "A question naming someone"
    (home / "private.yaml").write_text("services: {}\n")          # it can't change what is sold or approved
    with pytest.raises(Refused, match="may hold only"):
        Book(home)
    (home / "private.yaml").unlink()
    for name in ("sellbird.yaml", "revenue.yaml"):               # a real key under an innocent name
        good = (home / name).read_text(); key = "ghp_" + "a1B2" * 9
        (home / name).write_text(f"{good}\nnote: {key}\n")
        with pytest.raises(Refused, match="seems to hold a key") as e:
            Book(home)
        assert key not in str(e.value)
        (home / name).write_text(good)
    for line in ("smtp_password: x", "extra: {deep: [{api_key: x}]}"):
        (home / "revenue.yaml").write_text(f"{text}\n{line}\n")
        with pytest.raises(Refused, match="must not hold secrets"):
            Book(home)


def test_order_is_call_then_timing_then_fit(env):
    _, book, state = env
    d = "{}.example.com".format
    asyncio.run(book.load(state, [
        firm("plain"),
        firm("passed", ev("trigger", "Plan due.", d("passed")) | {"due": PAST}),
        firm("dated", ev("trigger", "Rule applies.", d("dated")) | {"due": SOON}),
        firm("buying", ev("intent", "Tender open.", d("buying")) | {"due": SOON}),
        firm("inferred", ev("intent", "Tender open.", d("inferred")), need="observed_gap"),
        firm("nobody", buyers=[]),
        account("Unknown Example", d("unknown"), evidence=[ev("scale", "Revenue of AED 900 million.", d("unknown"), "large")])]))
    recs = build(book, state)
    assert [(r["account"]["name"].split()[0], r["call"]) for r in recs] == [
        ("Buying", "qualified"), ("Dated", "qualified"), ("Plain", "qualified"), ("Passed", "qualified"),
        ("Inferred", "research first"), ("Nobody", "research first"), ("Unknown", "no evidenced need")]
    assert [r["priority"] for r in recs] == list(range(1, 8))
    by = {r["account"]["name"].split()[0]: r for r in recs}
    assert by["Passed"]["checks"]["timing"]["status"] == "not met" and by["Passed"]["campaign"]["may_state"] == [
        {"claim": "passed need", "source_url": "https://passed.example.com/stated_need"}]
    assert by["Inferred"]["campaign"]["may_state"][0]["claim"] == "Tender open." and by["Inferred"]["campaign"]["ask_do_not_state"] == ["inferred need"]


def test_what_is_missing_is_said_and_never_helps(env):
    _, book, state = env
    old = str(date.today() - timedelta(days=500))
    asyncio.run(book.load(state, [
        account("Bare Example", "bare.example.com", buyers=[], evidence=[ev("profile", "Makes pipes.", "bare.example.com")]),
        account("Old Example", "old.example.com", evidence=[ev("stated_need", "An old plan.", "old.example.com", CLIMATE, as_of=old), ev("intent", "An old tender.", "old.example.com", as_of=old)]),
        account("Rumour Example", "rumour.example.com", evidence=[
            ev("stated_need", "A blog says so.", "rumour.example.com", CLIMATE, host="blog.example.org"), ev("scale", "Large.", "rumour.example.com", "large"),
            ev("unverified", "Whether they hired someone.", "rumour.example.com")])]))
    by = {r["account"]["name"].split()[0]: r for r in build(book, state)}
    bare, stale, rumour = by["Bare"], by["Old"], by["Rumour"]
    assert bare["call"] == stale["call"] == "no evidenced need"
    for r in (bare, stale):
        assert r["buying_intent"] == intel.NONE and r["campaign"] == {"service": intel.NONE} and r["checks"]["timing"]["status"] == "unknown"
        assert any(x.startswith("need:") for x in r["not_known"])
    assert bare["buyers"] == intel.NONE and bare["roles_not_found"] == ["champion", "economic buyer", "evaluator"]
    assert {e["proof"] for e in stale["evidence"]} == {"out of date"}
    assert rumour["checks"]["need"]["status"] == "partly" and rumour["call"] != "qualified" and rumour["campaign"]["may_state"] == []
    assert "Whether they hired someone." in rumour["not_known"]


def test_an_old_job_title_or_an_opt_out_is_not_a_buyer(env):
    _, book, state = env
    a = firm("stale")
    for b in a["buyers"]:
        b["as_of"] = str(date.today() - timedelta(days=300))
    asyncio.run(book.load(state, [a, firm("out")]))
    cid = next(r["company_id"] for r in book.rank() if r["name"] == "Out Example")
    for p in asyncio.run(state.get_contacts_for_company(cid)):
        asyncio.run(state.update_prospect_status(p.id, "opted_out"))
    by = {r["account"]["name"].split()[0]: r for r in build(book, state)}
    assert by["Stale"]["call"] == "research first" and by["Stale"]["checks"]["buyer"]["status"] == "partly" and by["Stale"]["campaign"]["write_to"] == intel.NONE
    assert by["Out"]["buyers"] == intel.NONE and by["Out"]["call"] == "research first"


def test_a_plan_about_to_end_or_already_served_is_not_qualified(env):
    _, book, state = env
    def plan(n, days):
        a = firm(n); a["evidence"][0]["due"] = str(date.today() + timedelta(days=days)); return a
    asyncio.run(book.load(state, [plan("ending", 8), plan("open", 90), firm("served", ev("incumbent", "Has its own team.", "served.example.com"))]))
    got = {r["account"]["name"].split()[0]: r["call"] for r in build(book, state)}
    assert got == {"Open": "qualified", "Served": "research first", "Ending": "no evidenced need"}


def test_a_training_plan_without_an_end_date_is_never_qualified(three):
    _, spaces = three
    book, state = spaces["training"]
    s = book.settings
    def plan(n, days=None):
        d = f"{n}.example.com"; a = firm(n); a["segment"] = next(iter(s["segments"]))
        a["evidence"][0]["service"] = next(iter(s["services"]))
        a["buyers"][1]["title"] = s["roles"]["economic_buyer"][0]
        a["buyers"] = a["buyers"][1:]
        if days is not None:
            a["evidence"][0]["due"] = str(date.today() + timedelta(days=days))
        return a
    asyncio.run(book.load(state, [plan("undated"), plan("over", -30), plan("ending", 29), plan("running", 30), plan("long", 200)]))
    by = {r["account"]["name"].split()[0]: r for r in build(book, state)}
    assert {n: by[n]["call"] for n in ("Undated", "Over", "Ending", "Running", "Long")} == {
        "Undated": "research first", "Over": "no evidenced need", "Ending": "no evidenced need", "Running": "qualified", "Long": "qualified"}
    u = by["Undated"]
    assert "when the plan ends" in u["not_known"] and u["campaign"]["may_state"] == [] and u["campaign"]["ask_do_not_state"] == ["undated need"]
    assert "renew" not in json.dumps(by).lower()                 # an ended plan is never read as a renewal due


@pytest.mark.parametrize("where", ["esgweise", "riskweise"])
def test_an_opt_out_in_any_workspace_removes_the_person_or_the_company(three, where):
    root, spaces = three
    book, state = spaces["esgweise"]
    def listed():
        r = next(r for r in build(book, state) if r["account"]["name"] == "Shared Example")
        return r["call"], r["buyers"], r["campaign"].get("write_to")
    assert listed()[0] == "qualified"
    p = next(p for p in asyncio.run(state.get_contacts_for_company(next(a["company_id"] for a in book.rank() if a["name"] == "Shared Example"))))
    with sqlite3.connect(root / where / "data" / "sellbird.db") as c:
        c.execute("UPDATE prospects SET first_name=?, last_name=?, status='opted_out' WHERE company_id IN (SELECT id FROM companies WHERE domain='shared.example.com')", (p.first_name, p.last_name))
    assert listed() == ("research first", intel.NONE, intel.NONE)
    with pytest.raises(Refused, match="opted out"):
        asyncio.run(book.intro(state, p.id, "to_ask", "A Friend", "", "", BY))
    with sqlite3.connect(root / where / "data" / "sellbird.db") as c:
        c.execute("UPDATE prospects SET status='new'")
        c.execute("INSERT INTO suppressions (id, kind, value) VALUES ('s', 'domain', 'shared.example.com')")
    assert listed()[0] == "do not contact" and build(book, state)[-1]["account"]["name"] == "Shared Example"
    assert next(r for r in build(book, state) if r["account"]["name"] == "Only esgweise")["call"] == "qualified"


def test_the_same_company_under_a_second_website_is_refused(env):
    _, book, state = env
    asyncio.run(book.load(state, [account()]))
    with pytest.raises(Refused, match="ranked twice"):
        asyncio.run(book.load(state, [account("NORTHWIND EXAMPLE", "northwind-group.example.com")]))
    asyncio.run(book.load(state, [account()]))                   # loading it again is fine
    assert len(book.rank()) == 1


def test_a_question_that_blocks_the_whole_workspace_is_shown_first(three):
    _, spaces = three
    r = build(*spaces["training"])
    assert "permit" in r[0]["answer_first"][0] and intel.render(r).startswith("  BEFORE ANY CONTACT, founder:")
    assert build(*spaces["esgweise"])[0]["answer_first"] == []


def test_a_due_date_must_be_real_and_only_where_it_means_something(env):
    _, book, state = env
    for bad in (ev("trigger", "Soon.", D) | {"due": "next spring"}, ev("context", "Note.", D) | {"due": SOON}):
        with pytest.raises(Refused, match="due"):
            asyncio.run(book.load(state, [account(evidence=[bad])]))
    assert book.rank() == []


def test_a_passed_trigger_is_not_given_to_the_writer(env):
    _, book, state = env
    a = firm("late", ev("trigger", "GONE-DATE", "late.example.com") | {"due": PAST}, ev("trigger", "LIVE-DATE", "late.example.com") | {"due": SOON})
    asyncio.run(book.load(state, [a]))
    notes = asyncio.run(state.get_contacts_for_company(book.rank()[0]["company_id"]))[0].personalization_notes
    assert "LIVE-DATE" in notes and "GONE-DATE" not in notes


def test_the_command_reads_only_and_sends_nothing(tmp_path):
    home = tmp_path / "esgweise"; home.mkdir()
    for f in ("revenue.yaml", "sellbird.yaml"):
        (home / f).write_text(copy_of(f, "esgweise"))
    assert rev(tmp_path, "esgweise", "init").returncode == 0
    r = rev(tmp_path, "esgweise", "load", str(ROOT / "engine" / "examples" / "accounts.example.yaml"))
    assert r.returncode == 0, r.stderr                             # the example in the repository works as written

    def content():
        return [list(sqlite3.connect(p).iterdump()) for p in sorted((home / "data").glob("*.db"))]
    before = content()
    r = rev(tmp_path, "esgweise", "intel", "Northwind", "--json"); assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert len(got) == 1 and got[0]["workspace"] == "esgweise" and got[0]["checks"]["timing"]["status"] == "met"
    assert "NORTHWIND EXAMPLE" in rev(tmp_path, "esgweise", "intel").stdout.upper()
    assert content() == before
    with sqlite3.connect(home / "data" / "sellbird.db") as c:
        assert c.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0


def test_a_database_from_before_this_version_still_reads(env):
    home, book, state = env
    with sqlite3.connect(state.db_path) as db:       # an account always has its company in Sellbird's database
        db.execute("INSERT INTO companies (id, name, domain) VALUES ('c', 'Old', 'x.example.com')")
    with sqlite3.connect(book.path) as db:
        db.execute("INSERT INTO accounts (company_id, name, country, segment) VALUES ('c', 'Old', 'AE', 'Listed company')")
        db.execute("INSERT INTO evidence (company_id, kind, claim, source_url, seen_on) VALUES ('c', 'profile', 'x', 'https://x.example.com', ?)", (TODAY,))
    assert build(Book(home), state)[0]["call"] == "no evidenced need"
