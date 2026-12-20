# Staff

One persistent chief of staff for Bryan, with temporary specialists on demand. T3 supplies the conversations and provider choice. These files define the roles. A small SQLite ledger remembers the work.

## Start on omax

Use /home/bryan/code/staff in T3 with Current checkout. Paste the seed from [HANDOFF.md](HANDOFF.md) into a new thread with your chosen provider. The first exercise is offline. No background process, account connection, delegation or schedule is installed.

Requires Python 3.9+ with SQLite and America/Detroit time zone data. No package install. Run from the repository root.

~~~sh
python3 -m unittest discover -s tests -v
python3 staff.py context
python3 staff.py all
python3 staff.py add --help
python3 staff.py update --help
~~~

## Local queue

The first context read initializes .staff/staff.sqlite3. Each command emits JSON on success. The following examples change local state. Substitute actual approved items before use.

~~~sh
python3 staff.py add venue-check --action 'Confirm room availability' --owner Jordan --status waiting --check 2027-01-12 --source 'meeting note 12'
python3 staff.py update venue-check --status done --check clear --source 'reply 14' --reason 'Room confirmed'
python3 staff.py history venue-check
~~~

A key identifies one obligation across providers and reruns. Use open for a next action, waiting for someone else, decision for Bryan and done or dropped for closed records. Use --due only for a confirmed deadline. Use --check for a review date. Omitted fields on update are preserved. Dates accept YYYY-MM-DD or clear. Concurrent writes are serialized but the chief should be the only writer. Review history before changing a stale item.

Use [memory guidelines](memory/README.md) for private notes. Local state is plaintext and ignored by Git. Keep the same checkout for all chief sessions. A new worktree has separate state. The tests create their own temporary directories.

## Moving to recurring work

After a successful manual pilot, choose one recurring task on omax in T3 Settings → Scheduled tasks. Suggested starting point is 06:45 Detroit time, One thread (fresh session each run), Current checkout. Confirm the server time zone and inspect available tools and permissions first. Limit connectors to the needed operations. Written instructions by themselves do not restrict tool access. Run once manually and check the result before enabling recurrence.

Suggested offline scheduled prompt

> Read AGENTS.md, roles/chief-of-staff.md and workflows/morning.md. Run an offline preview using only the local queue and private priorities. Flag overdue decisions, reviews due today and commitments within 48 hours. Return the brief here. No writes to the queue, delegation or external tools.

For live runs specify approved source windows and local write scope explicitly in the task. Reconcile one schedule at a time. Use T3 workflows later only if several steps need to wait for each other. The Markdown procedures here are instructions, not installed automation.

## Portability check

Open a fresh thread using another provider in the same checkout. Ask it to read AGENTS.md and summarize python3 staff.py context, citing keys and next checks. Compare with the first thread. Provider tool access must be verified separately. [Organization](organization.md) explains how to hand off a bounded assignment.

## Persistent staff threads

See [ROUTING.md](ROUTING.md) for the thread directory and assignment commands. Run python3 bootstrap.py directory from this checkout to inspect live bindings. The configured daily review is independent of the interactive chief.
