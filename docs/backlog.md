# Backlog

Open items, most urgent first. Each needs the owner's OK before it is built. Go-live is the governorship election, Sat 6 Feb 2027. The presidential election on Sat 16 Jan 2027 is the live rehearsal.

When an item is done, delete it here in the same commit.

## Open

### Intermittent test: coordinator out of scope (found 24 Nov 2026)

`apps/api/tests/test_reviews_api.py::test_coordinator_out_of_scope_and_agents_are_refused` failed in 2 of 5 full runs of the API suite on the `national-geo` branch. It passed every time on its own and with its own file, and it does not touch the areas that branch changed. Find what it depends on (order, time, a shared fixture) and make it reliable: a test that fails at random hides a real failure.

### National load: run on Railway as a one-off command (found 24 Nov 2026)

`python -m app.cli import-national --file <workbook>` writes about 172,000 polling units in batches. Locally it takes about 75 s. From a laptop to Neon (about 240 ms away) it would take far longer and could stop halfway. Run it on Railway, next to the database, as a one-off command: dry run first, then the real run, with the workbook available to that run.

### Area lists and sign-in coverage at national size (found 24 Nov 2026)

`/lgas`, the ward lists, the senatorial-district and federal-constituency lists, the room's area selectors and the sign-in page's coverage counts returned every row in the database. Nationally that is 774 LGAs, 8,809 wards, 109 districts and 360 federal constituencies. They must work at national size:

- search (type to find) instead of 774-item dropdowns;
- limited to the reader's scope (coordinators) where the screen needs it;
- coverage counts that say what they count.

Check what the national screens already do before starting.

### CLIENT_PARTY and client_name (found 25 Nov 2026)

**CLIENT_PARTY:** decide whether it becomes a per-election setting or is removed. When it is unset the room is party-neutral: no party highlight, no lead line, and the INEC list shows the two parties with the most agent-reported votes. It is unset on staging.

**client_name** in `/auth/me` (the CLIENT_NAME setting): nothing reads it since the national room dropped client branding. Remove the field and the setting, or fold it into the same decision. Both fields are still in `apps/api/app/api/v1/auth.py` as of 8 Dec 2026.

### Super-admin Delete for archived elections with no election day (found 7 Dec 2026)

A super-admin Delete button for archived elections that have no election day was proposed. It waits for the owner's decision. Do not build it until then.

### Legal accounts: "Could not load the elections" on the legal desk (found 9 Dec 2026)

The legal team may not list elections (`GET /elections` answers "Not allowed"), but the legal desk page shows the election picker, so a legal account may see "Could not load the elections: Not allowed." there. The Incidents page already hides the picker for legal. Check on staging with a legal account, then either hide the picker for legal on the legal desk or give legal a read-only election list.

### Incident sent to the legal desk: mark it "Being handled"? (found 9 Dec 2026)

"Send to legal desk" creates an escalation linked to the incident but leaves the incident's own status as it was, so a report can stay "New" while the legal desk works on it. Consider marking it "Being handled" by the person who sent it (an event, audited), unless someone already handles it.

## Looks done: confirm, then delete

On 8 Dec 2026 the code suggested these items, found 21–25 Nov, are done. Confirm each one and delete it from this list.

- **Overview card heading names its scope (found 25 Nov).** The "all LGAs" heading no longer appears in the web app.
- **FCT council name at the national load (found 25 Nov).** `apps/api/app/services/national_import.py` renames FCT "MUNICIPAL" to "ABUJA MUNICIPAL AREA COUNCIL" (INEC's name). Check it in the dry-run report when the national load runs.
- **Overview by local government at national scope (found 25 Nov).** The "By local government" list no longer appears in the web app.

## Done

Kept here until the owner has seen them; then delete.

- **Election day ends at midnight Lagos (found 21 Nov; done 8 Dec 2026).** Election days run on their own window (07:00 to 12:00 the next day by default), not the calendar date. Checked on 8 Dec 2026 at 00:30 and 03:00 Lagos the morning after, in `apps/api/tests/test_overlapping_days.py`: polling-unit agents keep all three forms, check in, tap "accreditation started" and "voting started", and send a photo and a result with no "sent after the deadline" flag; ward and LGA agents keep their sheets and send them. A rehearsal and its replacement open at the same time no longer hide the replacement: each agent gets the open day they are listed on (newest first), and test days may no longer be created or moved so their hours overlap.
- **Agent import must handle 7,000+ rows (found 21 Nov; done 8 Dec 2026).** Agent lists are a background job with a review step. The 13,000-row test passes locally (confirm 14 to 18 s, down from 71 s) and on the Neon test branch. The coordinators' sheet is read as it comes ("DELIMITATION CODE (STATE-LGA-WARD-PU)", "AGENT NAME", "AGENT PHONE"; also "Delim", "Phone No", "GSM", "GSM Number", "Agent Phone Number"). Codes with and without the leading zero are accepted; codes Excel stripped of zeros are refused, never guessed. Rows with a code but no name and no phone are counted in the review as "polling units with no agent in the file", not as problems.
