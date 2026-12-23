# Roadmap

The only roadmap for the software. Updated 23 December 2026.
Target accounts, buyers, drafts and founder answers are private and stay on Kumar's Mac, never here.

**Next task for the business:** the founder says who at the pilot account would take a call, and what the group has done for it.
**Next software milestone:** the campaign brief generator (4). It has not been started.

## The twelve milestones
'Tested on invented data' means the tests and `./rev all pilot` pass. No email, meeting, deal or revenue here is real yet.

### 1. Three-workspace account intelligence
- **Status:** Implemented and tested. Live since 23 December 2026.
- **Evidence:** Merged as 638f24a; 214 tests; 11 real accounts ranked in three separate databases, none lost or changed on the switch.
- **Gap:** Five known defects, below. No automatic tests on GitHub.
- **Depends on:** None.
- **Commercial value:** Shows who to call first, and why not the others.
- **Next task:** Fix the five defects, each with a test that fails today.
- **Accepted when:** All five fixed, reviewed and switched on.

### 2. ICP and account intelligence refinement
- **Status:** Partially implemented.
- **Evidence:** Segments, services, fit weights and evidence rules in each `revenue.yaml`; tested.
- **Gap:** The weights are judgement: no real reply has tested them. Triggers are found by reading. No live account has a buying signal.
- **Depends on:** Real conversations; a paid source only if approved.
- **Commercial value:** Fewer wasted approaches.
- **Next task:** Refresh evidence that turns 400 days old from February 2027, best accounts first.
- **Accepted when:** Each account worked on has a need stated within the last 400 days, or is parked.

### 3. Buyer intelligence and committee coverage
- **Status:** Partially implemented.
- **Evidence:** Roles, dates and gaps for each account, in `intel`; tested.
- **Gap:** 1 of 11 live accounts has every key role confirmed as current. No recorded route to any buyer.
- **Depends on:** The founder's contacts; companies' own websites.
- **Commercial value:** Without a person and a route there is no meeting.
- **Next task:** Confirm the current holders of the key roles at the two accounts called 'qualified'.
- **Accepted when:** Every key role there has a named, current holder with a source, or is stated as empty.

### 4. Campaign brief generator
- **Status:** Not implemented.
- **Evidence:** Only its inputs exist: the `campaign` part of `intel --json`.
- **Gap:** The brief itself.
- **Depends on:** An offer the founder approves.
- **Commercial value:** Turns research into one agreed message and one ask.
- **Next task:** Print a one-page brief from one `intel` record, refusing whatever has no source.
- **Accepted when:** Each claim links to its evidence; inferred needs appear only as questions; an unapproved offer is marked.

### 5. Multi-channel orchestration
- **Status:** Not implemented.
- **Evidence:** Only the rules that stop clashes: no cold email while an introduction is live, 90 days between sister businesses; tested.
- **Gap:** No plan of steps across introduction, email and LinkedIn.
- **Depends on:** Milestones 4, 6 and 7.
- **Commercial value:** One coherent approach for each company.
- **Next task:** Write the order of steps for one account by hand and use it in the pilot.
- **Accepted when:** One account's steps, dates and owners show in `todo`.

### 6. LinkedIn and Instagram engagement preparation
- **Status:** Partially implemented.
- **Evidence:** Post drafts with approve and skip, one playbook for each business; tested. The playbooks are off.
- **Gap:** No monitoring or comment drafts, no Instagram discovery, no real post written.
- **Depends on:** Buyers' real questions; Kumar's accounts.
- **Commercial value:** Familiarity before a first call; not a source of leads yet.
- **Next task:** Draft one post for each business from a question a real buyer asked.
- **Accepted when:** Three posts approved or rejected by Kumar; nothing published by software.

### 7. Personalised email preparation and approval
- **Status:** Implemented and tested on invented data.
- **Evidence:** Drafts from sourced facts only; only Kumar's signature lets an email send; tested.
- **Gap:** Loaded addresses stay guesses and are never emailed. No mailbox, passphrase or approved offer.
- **Depends on:** Legal advice, outreach domain, founder's offers.
- **Commercial value:** Reaches buyers nobody can introduce.
- **Next task:** Add a command that checks one loaded address, asking before it spends.
- **Accepted when:** A checked address can be drafted to; an unchecked one can't.

### 8. Reply management and lead qualification
- **Status:** Implemented and tested on invented data.
- **Evidence:** Replies stop the sequence; `qualify` needs every answer in words; tested.
- **Gap:** No real reply yet. Two of the five known defects are here.
- **Depends on:** Milestone 7 or an introduction.
- **Commercial value:** No interested buyer is missed.
- **Next task:** Fix the declined lead and the colleague who waits for nothing.
- **Accepted when:** Both cases show in `todo` with the right next command.

### 9. Meeting coordination and founder handover
- **Status:** Implemented and tested on invented data.
- **Evidence:** `brief`, `founder`, `meeting`: no meeting without the founder's yes; tested.
- **Gap:** No calendar link: times are agreed by hand. No real meeting yet.
- **Depends on:** A qualified lead; the founder's availability.
- **Commercial value:** The first point where revenue becomes possible.
- **Next task:** Use it for the first real introduction.
- **Accepted when:** One real meeting recorded with the founder's own words.

### 10. Pipeline management
- **Status:** Implemented and tested on invented data.
- **Evidence:** One stage for each person, `todo`, `later`, `all report`; tested.
- **Gap:** A reopened lead can use its earlier meeting. No real opportunity in it.
- **Depends on:** Milestone 9.
- **Commercial value:** Nothing stalls unseen.
- **Next task:** Fix the reopened lead.
- **Accepted when:** A reopened lead needs a new meeting before a proposal.

### 11. Proposal and opportunity tracking
- **Status:** Partially implemented.
- **Evidence:** Proposal, won and lost, with value and the founder's words; tested on invented data.
- **Gap:** No proposal documents, expiry dates or versions. A reopened deal can reuse its old value.
- **Depends on:** Founder sets scope and price.
- **Commercial value:** Shows what is really on the table.
- **Next task:** Fix the reused value.
- **Accepted when:** A win or proposal after a reopened deal needs its own value.

### 12. Revenue attribution and reporting
- **Status:** Implemented and tested on invented data.
- **Evidence:** Each result is credited once, to the campaign or introduction that began it; tested.
- **Gap:** No real revenue to attribute.
- **Depends on:** Milestones 9 to 11.
- **Commercial value:** Shows which work earns money.
- **Next task:** Run the report after the first real meeting.
- **Accepted when:** The report matches a hand count of real records.

## Completed and tested
Run with the commands in `engine/README.md`. 214 tests pass on Sellbird 0.5.0 (commit b9787e4).

| Item | Evidence |
|---|---|
| Three independent workspaces: settings, keys, mailbox, database | `test_two_workspaces_share_the_tool_and_nothing_else`, `test_keys_config_skills_database_and_saved_passwords_stay_in_their_workspace` |
| Settings or a database from another workspace are refused; every account carries its workspace | `test_settings_or_a_database_from_another_workspace_are_refused` |
| Own segments, services, offers and countries. GCC for all, India for ESGweise and Corporate Training only | `test_the_three_configurations_share_no_service_offer_or_segment_by_accident` |
| Accounts need sourced, dated evidence. Missing or old evidence earns nothing | `test_what_is_missing_old_or_unverified_earns_nothing` |
| `intel`: call, order, timing, buyers, route, proof level, what isn't known, campaign inputs | `test_intel.py`, 18 tests; 21 safeguards broken on purpose, all noticed |
| Opt-outs in any workspace remove the person or company from `intel`, introductions and drafts | `test_an_opt_out_in_any_workspace_removes_the_person_or_the_company` |
| A training plan with no end date, or ending within 30 days, is never qualified | `test_a_training_plan_without_an_end_date_is_never_qualified` |
| The same company under a second website is refused; keys in settings are refused | `test_the_same_company_under_a_second_website_is_refused`, `test_secrets_in_settings_are_refused_and_private_questions_stay_beside_them` |
| 128 problems found by twelve code reviews and one adversarial check: 127 fixed, one listed under Known limits | `test_safeguards.py` |
| An old database without workspace labels opens only in the workspace it belongs to; `todo` and the report respect opt-outs from sister workspaces | `test_safeguards.py` |
| Only Kumar's signature on the exact email lets it send | `test_only_a_signed_approval_of_this_exact_email_sends` |
| Introductions, qualification, founder's answer, meeting, proposal, won, report | `./rev all pilot`: 14 stages in each workspace, invented companies, network off |

## Implemented but untested
| Item | Missing |
|---|---|
| Email drafts for ESGweise's new ISO readiness service | No account needs it yet. The founder decides its order against ESG work |
| `intel` on a new Mac | Tests ran on one Mac only |

## Partially implemented
| Item | Works | Missing |
|---|---|---|
| Company discovery | Sellbird's discovery, and `candidates` for lists we read | The free source has no category for banks, listed companies or large employers |
| Finding triggers and buying intent | Recorded with source and date, checked, ordered | Found by reading, not automatically. No live account has a buying signal yet |
| LinkedIn and Instagram | Post drafts with approval | Monitoring and Instagram discovery. Nothing can publish |
| Nurture | "Not now" returns on its date | Nurture content |

## Known defects
Found by the thirteenth review, on the merged version. None sends an email, leaks data or passes an approval. No live account has reached any of them.
- A win or proposal recorded without a value on a reopened deal takes the value from before it was lost.
- A reopened lead can go to a proposal on its earlier meeting.
- A lead the founder declines drops out of `todo` but still holds its colleagues until it is rejected with `qualify`.
- `todo` can suggest a step back for an introduction, with a fixed example date.
- After someone replies and is closed, the screens can say a colleague waits for a first email that Sellbird won't write.

## Known limits
- An address loaded with an account stays a guess, and Sellbird never emails a guess. A command that checks it with a verifier is needed before the first campaign.
- A company that changes its name must be loaded under its old name until someone renames it here.
- The approval signature stops mistakes and ordinary scripts, not a program under the same Mac login that sets out to replace the approval key or this code.
- Training plans record an end date, not a start date.
- Someone who opted out and is listed under another spelling and another address is not recognised.

## Not implemented
- Automatic tests on GitHub.
- India: no accounts, consent rules not researched.

## External dependencies
Sellbird on the same Mac. A mailbox on an outreach domain. An email checker. A paid discovery source, only if approved. Apify and Publora for LinkedIn: not recommended now.

## Blockers
| Blocker | Who | Blocks |
|---|---|---|
| Someone at the pilot account who would take a call | Founder | First conversation |
| Yes or no to each offer | Founder | Any message making it |
| Past Riskweise work for the target firms | Founder | Riskweise offers |
| Dubai training permit | Founder, then the regulator in writing | All Training contact |
| Consent rules for cold email in the UAE | Local lawyer | Cold email |
| Approval passphrase, target decisions | Kumar | Sending, drafting |
