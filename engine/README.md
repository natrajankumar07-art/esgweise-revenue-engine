# Revenue engine: how to use it

`./rev <workspace> <command>` runs Sellbird for one workspace: `esgweise`, `riskweise` or `training`. Run it from this folder. **Start with `./rev esgweise todo`**: it lists what is waiting for you, with the command for each.

Always use `rev`. Plain `sellbird` can't run or send from a workspace: it stops with "isn't set up yet" or a line naming `start-this-workspace-with-rev`. Don't run `sellbird setup` then, use `rev`. Plain `sellbird outbox --approve` can still write "approved" in the database, but that sends nothing: only your signature does. The dashboard's Approve buttons say no and name the command to use; its reject, edit and pause buttons work. Texts and Instantly are off, because they never pass the approval check.

| Step | Command | Who |
|---|---|---|
| **See what needs you** | `todo` | anyone |
| **See all businesses at once** | `./rev all report`, or add `--save` to keep a copy in `reports/`. Questions with no other home go in `open_questions` in `revenue.yaml`, or in `private.yaml` beside it if they name a real person or company (Git ignores that file; it can also list a target's own file host under `primary_sources`) | anyone; changes nothing |
| Test the whole workflow in every business | `./rev all pilot`: invented companies, temporary copy, nothing sent | anyone |
| See companies found but not researched | `candidates`, or `candidates FILE` to add some (a list of `name`, `domain`, `url`, `seen_on`) | anyone |
| Someone said "not now" | `later "Name" --on YYYY-MM-DD --why "their words"`: cancels their queued emails, returns in `todo` that day | anyone |
| Save a LinkedIn or Instagram draft | `post FILE`, once Kumar has run `social on buyer_question`. Read with `post`, then `social approve ID` or `social skip ID` | drafting: anyone; the rest: Kumar |
| See every decision, approval and send | `log` | anyone |
| Add researched accounts | `load research/file.yaml` (copy `engine/examples/accounts.example.yaml`; the file replaces that account's evidence) | anyone |
| See the ranking | `rank`: how well each account matches what we sell | anyone |
| **See who to work on first, and why** | `intel`, or `intel NAME`. `--json` gives the full record for a campaign brief: checked facts, triggers, buyers, offer, and what is not known | anyone; changes nothing |
| Approve a target | `target "Northwind" approved --reason "..."` | Kumar, in a terminal |
| Read a sample message | `draft "Sam Rivers"` (never enters the Outbox) | anyone |
| Choose your approval passphrase (once, for all workspaces) | `approver` | Kumar, in a terminal |
| Write the campaign | `run` | anyone |
| Read each email, then approve or reject it | `approve` (one passphrase at the end covers the batch) | Kumar, in a terminal |
| Stop an email for good, even an approved one | `reject ID` | anyone |
| Track a warm introduction | `intro NAME --via "Who"`, then `intro NAME asked --follow-up 2027-01-12`, later `agreed`, `introduced --outcome "..."`, `declined` or `no_answer`. `intro` alone lists them; `intro NAME` shows one | anyone; sends nothing |
| Qualify a lead that replied or was introduced | `qualify NAME qualified` | Kumar |
| Brief the founder | `brief NAME` | anyone |
| Record the founder's answer | `founder NAME accepted --said "..."` | Kumar |
| Record the meeting | `meeting NAME --at 2027-01-12T10:00+04:00` (sends no invitation) | Kumar |
| Record the opportunity | `deal NAME proposal --value 1000 --founder-said "..."`, later `won` (also needs the founder's words) or `lost` | Kumar |
| Pipeline and revenue by campaign | `report` | anyone |

A cold email leaves only when all of these are true: you approved the account, you signed that exact email with `approve` (an edit, a second send or a copied approval needs a new one), the founder approved the offer (copy the `founder_approved` line `todo` prints into `revenue.yaml`; editing the offer cancels it), the country is `open`, the person's job was confirmed in the last 180 days, no sister workspace has an opt-out from them or wrote to that company in 90 days, and sending isn't paused. It also waits if the person is already a lead or being introduced, and is cancelled if the offer changed after it was written. A question marked `first` in `open_questions` stops cold email until you delete it.

**How `intel` orders accounts:** first the call (qualified, in hand, research first, weak fit, no evidenced need, rejected), then timing (someone buying now, a date ahead, nothing known, a date that passed), then whether someone can introduce us, then fit. *Qualified* needs all of: a need the company states itself in a primary source, tier A or B, a current buyer in a required role, and nobody already doing the work. A stated plan with a `due` date stops counting 30 days before it ends. In Corporate Training a plan with no end date is never *qualified*. A buying signal with no date counts for 90 days. *In hand* means someone there is already talking to us or asked us to come back later; a contact you rejected or lost no longer counts as a buyer. Anyone who opted out, in any workspace, is left out, and a company that did is *do not contact*. Anything missing is listed as not known and never counts in the account's favour.

Settings: `workspaces/NAME/revenue.yaml` (ICP, services and offers, ranking, countries, criteria), `sellbird.yaml` (sender, offer), `.env` (this workspace's keys only).
On a new Mac, install Sellbird, then run `.venv/bin/pip install cryptography` in its folder: approvals are signed with it.

A new workspace is a new folder in `workspaces/` with its own `revenue.yaml`, `sellbird.yaml` and `skills/` (copy them from a workspace here and change them), then `./rev NAME init`.

Tests: the three files in `engine/tests/`. Run them after every Sellbird upgrade. One fails if Sellbird adds a key we don't isolate.
