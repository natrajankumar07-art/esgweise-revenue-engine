# Roadmap

The only roadmap for the software. Updated 23 December 2026.
Target accounts, buyers, drafts and founder answers are private and stay on Kumar's Mac, never here.

**Next task:** switch the private folder on Kumar's Mac to this version, after this branch is merged. Back up, copy `engine/` and the settings, move questions and file hosts that name targets into `private.yaml`, add end dates to the Corporate Training plans, then run `intel` in all three.

## Phases
| Phase | State |
|---|---|
| 1. Workspaces, evidence, ranking | Done and tested |
| 2. Account intelligence: who first, why, what isn't known | Done and tested, not yet switched on for the live accounts |
| 3. Campaign preparation: email drafts, post drafts, offers | Partly done; offers wait for the founder |
| 4. First real conversation, through an introduction | Waiting on the founder |
| 5. Email outreach | Blocked: legal advice, mailbox |
| 6. Pipeline and revenue | Built and tested on invented data only |

## Completed and tested
Run with the commands in `engine/README.md`. 205 tests pass on Sellbird 0.5.0 (commit b9787e4).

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
| 121 problems found by eleven code reviews and one adversarial check: 120 fixed, one listed under Known limits | `test_safeguards.py` |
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

## Known limits
- An address loaded with an account stays a guess, and Sellbird never emails a guess. A command that checks it with a verifier is needed before the first campaign.
- A company that changes its name must be loaded under its old name until someone renames it here.
- The approval signature stops mistakes and ordinary scripts, not a program under the same Mac login that sets out to replace the approval key or this code.
- Training plans record an end date, not a start date.
- Someone who opted out and is listed under another spelling and another address is not recognised.

## Not implemented
- Campaign brief written from an `intel` record. The inputs are in its `campaign` part.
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
