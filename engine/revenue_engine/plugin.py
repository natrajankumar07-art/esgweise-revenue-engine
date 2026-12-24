"""Loads into Sellbird through its extension hook: one send rule, one command."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import yaml

from revenue_engine import approval
from revenue_engine.core import INTRO, Book, Refused, _where, now, founder_approved

PAUSE = "New workspace: cold sending stays off until the launch blockers are cleared."


def home() -> Path:
    from sellbird import paths
    return Path(paths.PROJECT_ROOT)


async def send_gate(check):
    """target_gate, and an email that must wait goes to the back of the queue:
    Sellbird reads only the oldest few, so waiting ones would stop the rest."""
    from sellbird.send_hooks import Hold
    try:
        verdict = await target_gate(check)
    except Exception:                       # Sellbird holds it too
        to_the_back(check.item.get("id"))
        raise
    if isinstance(verdict, Hold):
        to_the_back(check.item.get("id"))
    return verdict


def to_the_back(outbox_id) -> None:
    at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    with closing(sqlite3.connect(home() / "data" / "sellbird.db", timeout=20)) as db, db:
        db.execute("UPDATE outbox SET send_at = ? WHERE id = ? AND COALESCE(send_at, '') < ?", (at, outbox_id, at))


async def target_gate(check):
    """Every email needs Kumar's signature on its exact text. A cold one
    also needs an approved account and offer, a current contact and a cleared
    country. An error here holds it. What passes is written to the log."""
    from sellbird.send_hooks import Cancel, Hold
    from sellbird.config import load_config
    book, item = Book(home()), check.item
    # Sellbird reads its settings once, when it starts. The address and opt-out
    # line under the email must be the ones Kumar signs, so both come from the file.
    if check.config is not None:
        check.config.compliance = load_config(str(book.config_file())).compliance
    state, why = approval.problem(book, item, check.config)
    if state:
        return (Cancel if state == "cancel" else Hold)(why)
    to = check.prospect             # an opt-out in any workspace stops every email, answers included
    told = book.opted_out(book.domain({"company_id": getattr(to, "company_id", "") or ""}), item.get("to_email") or "",
                          getattr(to, "first_name", "") or "", getattr(to, "last_name", "") or "")
    if told:
        return Cancel(f"they asked {told} not to write again")
    if check.cold:
        why = book.cold_verdict(getattr(check.prospect, "company_id", "") or "", getattr(check.prospect, "id", ""))
        if why.startswith("REJECTED"):
            return Cancel(why)
        if why:
            return Hold(why)
        why = book.offer_changed(check.prospect.company_id, item)
        if why:
            return (Cancel if why.startswith("REJECTED") else Hold)(why)
        state, why = book.elsewhere(item.get("to_email") or "", book.domain({"company_id": to.company_id}))
        if state:
            return (Cancel if state == "stop" else Hold)(why)
    # Sellbird asks twice; 'sending' is the last time, right before it leaves.
    # Logging it there uses the approval up.
    if item.get("status") == "sending":
        book.log(check.prospect.id, "email", "released", {"outbox_id": item.get("id"), "kind": item.get("kind"),
                 "subject": item.get("subject")}, book.settings["owner"])
    return None


def confirm(owner: str, what: str) -> str:
    """Decisions are typed by a person at a terminal. A script or an agent
    has no terminal, so it is refused."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refused(f"this is {owner}'s decision: run it yourself in a terminal")
    print(f"\n  {what}")
    if input(f"  Type {owner.split()[0]} to confirm: ").strip().lower() != owner.split()[0].lower():
        raise Refused("not confirmed; nothing changed")
    return owner


def passphrase(owner: str, again: bool = False) -> str:
    from getpass import getpass
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refused(f"this is {owner}'s decision: run it yourself in a terminal")
    got = getpass(f"  {owner.split()[0]}'s approval passphrase: ")
    if again and getpass("  The same again: ") != got:
        raise Refused("they differ; nothing was saved")
    return got


def _pick_account(book: Book, text: str) -> dict:
    hits = [a for a in book.rows("SELECT * FROM accounts") if a["company_id"] == text or text.lower() in a["name"].lower()]
    hits = [a for a in hits if a["name"].lower() == text.lower()] or hits
    if len(hits) != 1:
        raise Refused(f"'{text}' matches {len(hits)} accounts" + (": " + ", ".join(h["name"] for h in hits) if hits else ""))
    return hits[0]


async def _pick_person(book: Book, state, text: str):
    people = [p for a in book.rows("SELECT company_id FROM accounts")
              for p in await state.get_contacts_for_company(a["company_id"])]
    hits = [p for p in people if p.id == text or (p.email and p.email == text.lower())
            or text.lower() in f"{p.first_name} {p.last_name}".lower()]
    hits = [p for p in hits if p.full_name().lower() == text.lower()] or hits
    if len(hits) != 1:
        raise Refused(f"'{text}' matches {len(hits)} people in this workspace's accounts" + "".join(f"; {p.full_name()}, {p.company}: {p.id}" for p in hits))
    return hits[0]


def _read_list(path: str):
    """A research file: a list of entries, or a clear reason why not."""
    f = Path(path).expanduser()
    try:
        got = yaml.safe_load(f.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        raise Refused(f"can't read {f}") from None
    except yaml.YAMLError as e:
        raise Refused(f"{f.name} is not valid YAML{_where(e)}") from None
    if not isinstance(got, list) or not got or not all(isinstance(x, dict) for x in got):
        raise Refused(f"{f.name} must be a list with at least one entry; see engine/examples")
    return got


async def run(args) -> None:
    from sellbird.state import StateManager
    book, state = Book(home()), StateManager()
    await state.init_db()
    s, owner = book.settings, book.settings["owner"]
    if args.do == "init":
        from sellbird.home import bundled_defaults, seed_home
        try:
            made = seed_home(home(), bundled_defaults())         # only what Sellbird ships: see isolate.py
        except RuntimeError as e:
            raise Refused(str(e)) from None
        env = home() / ".env"
        if not env.exists():
            env.write_text("# Keys for this workspace only. See .env.example for the names.\n"); env.chmod(0o600)
        book.upgrade()
        if not await state.get_setting("sending_paused"):
            await state.set_setting("sending_paused", PAUSE)
        print(f"  {s['workspace']}: {len(made)} default files added, sending paused.")
    elif args.do == "load":
        print(" ", await book.load(state, _read_list(args.file)))
    elif args.do == "rank":
        for i, r in enumerate(book.rank(), 1):
            print(f"\n  {i}. {r['name']} ({r['country']}, {r['segment']})   Tier {r['tier']}   fit {r['total']}/100")
            for line in r["why"]:
                print(f"       {line}")
            if r["closed"]:
                print(f"     DO NOT CONTACT: they asked {r['closed']} not to write")
            print(f"     Buying intent: {r['intent']}")
            print(f"     Buyers: {r['buyers']}")
            print(f"     Target: {r['target']}. Cold contact: {r['cold_contact']}." + (f" Check first: {'; '.join(r['unverified'])}" if r["unverified"] else ""))
        print("\n  Fit says how well an account matches what we can sell. It does not say they want to buy.")
    elif args.do == "intel":
        from revenue_engine import intel
        got = await intel.build(book, state)
        if args.account:
            name = _pick_account(book, args.account)["name"]
            got = [r for r in got if r["account"]["name"] == name]
        print(json.dumps(got, indent=2, ensure_ascii=False) if args.json else intel.render(got))
    elif args.do == "todo":
        for line in await book.todo(state):
            print("  " + line)
    elif args.do == "summary":
        from revenue_engine.overview import MARK
        print(MARK + json.dumps(await book.summary(state)))
    elif args.do == "log":
        for line in await book.history(state):
            print("  " + line)
    elif args.do == "approver":
        print(f"\n  This makes {owner} the only person who can approve email, in every workspace.\n"
              "  Nobody can recover the passphrase. Don't share it, or type it into a chat or an agent.")
        approval.create(home(), owner, passphrase(owner, again=True))
        print("  Saved.")
    elif args.do == "approve":
        from sellbird.config import load_config
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise Refused(f"this is {owner}'s decision: run it yourself in a terminal")
        cfg = load_config()
        items = [i for i in await approval.waiting(book, state, cfg) if args.id in ("", i["id"])]
        yes = []
        for n, i in enumerate(items, 1):
            if (await state.get_outbox_item(i["id"]))["status"] not in ("pending_review", "approved"):
                continue                        # went with an email rejected a moment ago
            print(f"\n  {n} of {len(items)}   {i['id']}   {i['kind']}, step {i['step']}\n  To: {i['to_email']}\n  Subject: {i['subject']}\n\n{i['body']}\n" + (f"\n{approval.footer(cfg)}\n" if i["kind"] == "sequence" else ""))
            a = input("  a = approve, r = reject this email, Enter = later: ").strip().lower()
            if a == "a":
                yes.append(i)
            elif a == "r":
                await approval.reject(book, state, i["id"], owner)
                print("  Rejected.")
        if yes:
            await approval.approve(book, state, cfg, yes, passphrase(owner))
        print(f"\n  Approved {len(yes)}. This allows those emails only, not a meeting, a price or a proposal." if items else "  No email is waiting.")
    elif args.do == "reject":
        n = await approval.reject(book, state, args.id, owner if sys.stdin.isatty() else "command")
        print("  Rejected. It can't be sent." if n else "  Nothing with that id is waiting to send.")
    elif args.do == "intro":
        if not args.person:
            for line in await book.intros(state):
                print("  " + line)
            return
        p = await _pick_person(book, state, args.person)
        if not (args.status or args.via or args.outcome or args.follow_up):                    # looking is not recording
            i = book.intro_of(p.id)
            print(f"  {p.full_name()}, {p.company}: " + (f"{i['decision'].replace('_', ' ')}, via {i['detail']['via']}" if i else "no introduction recorded"))
            return
        if not args.status and (args.outcome or args.follow_up):
            raise Refused(f"say where the introduction stands, one of {', '.join(INTRO)}; nothing was recorded")
        got = await book.intro(state, p.id, args.status or "to_ask", args.via, args.outcome, args.follow_up,
                               owner if sys.stdin.isatty() else "assistant")
        print(f"  Recorded: {p.full_name()}, {p.company}, via {got['via']}: {got['status'].replace('_', ' ')}. Nothing was sent.")
    elif args.do == "later":
        p = await _pick_person(book, state, args.person)
        await book.later(state, p.id, args.on, args.why, owner if sys.stdin.isatty() else "assistant")
        print(f"  Recorded: go back to {p.full_name()} on {args.on}. Their queued emails are cancelled. Nothing was sent.")
    elif args.do == "candidates":
        if args.file:
            print(f"  {await book.suggest(state, _read_list(args.file))} new.")
        for c in await book.candidates(state):
            print(f"  {c['name']} ({c['domain'] or 'no website'}), from {c['source']}: {c['url'] or 'no link'}")
        print("\n  Found, not researched. Each becomes an account with `load`, once there is evidence.")
    elif args.do == "post":
        from sellbird import social
        if args.file:
            try:
                body = Path(args.file).expanduser().read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raise Refused(f"can't read {args.file}") from None
            got = await social.draft(state, playbook_key=args.playbook, platform=args.platform, body=body, by="agent")
            if not got["success"]:
                raise Refused(got["message"])
            print(f"  Saved as {got['id']}. It waits for {owner}. Nothing was posted.")
            return
        for x in (await social.overview(state))["waiting"]:
            print(f"\n  {x['id']}   {x['platform_label']}\n\n{x['body']}\n")
        print("  Nothing here is ever posted for you.")
    elif args.do == "target":
        a = _pick_account(book, args.account)
        by = confirm(owner, f"{args.decision} {a['name']} as a target: {args.reason}")
        await book.decide_target(state, a["company_id"], args.decision, args.reason, by)
        print("  Saved. This does not send anything.")
    elif args.do == "draft":
        p = await _pick_person(book, state, args.person)
        if p.status == "opted_out" or book.opted_out(book.domain({"company_id": p.company_id}), p.email, p.first_name, p.last_name):
            raise Refused("this person opted out")
        if book.other_offer():
            raise Refused("'Your offer' in Sellbird's settings holds an offer the founder has not approved. Put back the text from sellbird.yaml")
        await book.sync(state, p.company_id); p = await state.get_prospect(p.id)        # today's facts and offer
        from sellbird.agents.writer import Writer, _names, load_email_rules
        from sellbird.brain import Brain
        from sellbird.config import load_config
        cfg = load_config()
        w = Writer(Brain(state, cfg.brain), state, cfg)
        w.skills, w.email_rules = w.brain.load_skills_for_agent("writer"), load_email_rules(cfg)
        d = await w._write_personal_email(p)
        d = await w._keep_to_rules(d, step=1, names=_names(p)) if d else None
        if not d:
            raise Refused("no usable draft came back")
        book.write("INSERT INTO drafts (prospect_id, subject, body, at) VALUES (?,?,?,?)", (p.id, d["subject"], d["body"], now()))
        if not founder_approved(book.offer(p.company_id)):
            print("\n  The offer in this draft is a PROPOSAL. The founder has not approved it, so it can't be sent.")
        print(f"\n  DRAFT ONLY, not in the Outbox. To: {p.full_name()}, {p.title}, {p.company}\n  Subject: {d['subject']}\n\n{d['body']}\n")
    elif args.do == "qualify":
        p = await _pick_person(book, state, args.person)
        if args.decision == "rejected":
            answers = {"reason": args.reason}
            if not args.reason.strip():
                raise Refused("give --reason")
        else:
            confirm_first = sys.stdin.isatty()
            if not confirm_first:
                raise Refused(f"this is {owner}'s decision: run it yourself in a terminal")
            answers = {q: input(f"  {q}: ") for q in s["qualification"]}
        await book.qualify(state, p.id, answers, args.decision, confirm(owner, f"Mark {p.full_name()} as {args.decision}"))
        print("  Saved.")
    elif args.do == "brief":
        p = await _pick_person(book, state, args.person)
        text = await book.brief(state, p.id)
        out = home() / "data" / "briefs"; out.mkdir(exist_ok=True)
        path = out / f"{p.id}.md"; path.write_text(text)
        print(text + f"\n  Saved: {path}")
    elif args.do == "founder":
        p = await _pick_person(book, state, args.person)
        book.founder(p.id, args.decision, args.said, confirm(owner, f"The founder {args.decision} {p.full_name()}: {args.said}"))
        print("  Saved.")
    elif args.do == "meeting":
        p = await _pick_person(book, state, args.person)
        got = await book.meeting(state, p.id, args.at, confirm(owner, f"Record a meeting with {p.full_name()} at {args.at}"))
        print(f"  Recorded. {got['cancelled']} queued emails cancelled. No invitation was sent.")
    elif args.do == "deal":
        p = await _pick_person(book, state, args.person)
        by = confirm(owner, f"{p.full_name()} -> {args.stage}, value {args.value} {s['currency']}")
        print(" ", await book.deal(state, p.id, args.stage, args.value, args.next, by, args.founder_said))
    elif args.do == "report":
        rep = await book.report(state)
        if args.json:
            print(json.dumps(rep, indent=2)); return
        t = book.rank()
        print(f"\n  {s['workspace']}: {len(t)} accounts, {sum(a['target'] == 'approved' for a in t)} approved as targets")
        for k, r in rep.items():
            print(f"\n  {k}\n     " + ", ".join(f"{n.replace('_', ' ')} {v}" for n, v in r.items()) + f" ({s['currency']})")
        if not rep:
            print("  No activity yet.")


def configure(parser):
    sub = parser.add_subparsers(dest="do", required=True)
    for n in ("init", "rank", "todo", "log", "summary"):
        sub.add_parser(n)
    sub.add_parser("load").add_argument("file")
    x = sub.add_parser("intel"); x.add_argument("account", nargs="?", default=""); x.add_argument("--json", action="store_true")
    sub.add_parser("approver")
    sub.add_parser("approve").add_argument("id", nargs="?", default="")
    sub.add_parser("reject").add_argument("id")
    x = sub.add_parser("intro"); x.add_argument("person", nargs="?", default=""); x.add_argument("status", nargs="?", choices=INTRO)
    x.add_argument("--via", default=""); x.add_argument("--outcome", default=""); x.add_argument("--follow-up", default="")
    x = sub.add_parser("later"); x.add_argument("person"); x.add_argument("--on", required=True); x.add_argument("--why", required=True)
    sub.add_parser("candidates").add_argument("file", nargs="?", default="")
    x = sub.add_parser("post"); x.add_argument("file", nargs="?", default=""); x.add_argument("--platform", default="linkedin", choices=["linkedin", "instagram"]); x.add_argument("--playbook", default="buyer_question")
    x = sub.add_parser("target"); x.add_argument("account"); x.add_argument("decision", choices=["approved", "rejected"]); x.add_argument("--reason", required=True)
    for n in ("draft", "brief"):
        sub.add_parser(n).add_argument("person")
    x = sub.add_parser("qualify"); x.add_argument("person"); x.add_argument("decision", choices=["qualified", "rejected"]); x.add_argument("--reason", default="")
    x = sub.add_parser("founder"); x.add_argument("person"); x.add_argument("decision", choices=["accepted", "declined", "more_info"]); x.add_argument("--said", required=True)
    x = sub.add_parser("meeting"); x.add_argument("person"); x.add_argument("--at", required=True)
    x = sub.add_parser("deal"); x.add_argument("person"); x.add_argument("stage", choices=["proposal", "won", "lost"]); x.add_argument("--value", type=int); x.add_argument("--next", default=""); x.add_argument("--founder-said", default="", help="the founder's own words, needed for proposal and won")
    sub.add_parser("report").add_argument("--json", action="store_true")

    def go(args):
        try:
            asyncio.run(run(args))
        except Refused as e:
            print(f"  Refused: {e}", file=sys.stderr)
            raise SystemExit(1)
    return go


def guard_writer() -> None:
    """Sellbird's Writer, held to this workspace's rules: today's facts, only
    approved accounts, and one company's facts never in another's emails."""
    from sellbird.agents.writer import Writer
    if hasattr(Writer, "_rev"):
        return
    run, group = Writer.run, Writer._group_prospects
    Writer._rev = True

    async def run_ours(self):
        book = Book(home())
        await book.before_writing(self.state)
        told, add = datetime.fromisoformat(now()), self.state.add_campaign

        async def add_dated(campaign):          # dated by when the Writer got its facts, not when it finished
            campaign.created_at = told
            return await add(campaign)
        self.state.add_campaign = add_dated
        try:
            return await run(self)
        finally:
            del self.state.add_campaign
            await book.withdraw_stale(self.state)

    def one_company_each(self, prospects):
        by = {}
        for p in prospects:
            by.setdefault(p.company_id, []).append(p)
        return {f"{people[0].company}: {key}": batch for people in by.values() for key, batch in group(self, people).items()}
    Writer.run, Writer._group_prospects = run_ours, one_company_each


async def refresh(ctx) -> None:
    """Every cycle: who may be written to today. The Writer alone can't do it:
    Sellbird starts it only when someone is already waiting to be written to."""
    book = Book(home())
    await book.before_writing(ctx.state)
    await book.withdraw_stale(ctx.state)


def install(registry):
    from revenue_engine.isolate import _config_guard
    _config_guard()
    approval.close_other_ways(lambda: home())
    guard_writer()
    registry.add_tick_step("revenue.refresh", refresh)
    registry.add_send_rule("revenue.target", send_gate)
    registry.add_cli_command("revenue", configure, help="Accounts, gates and attribution for this workspace")
