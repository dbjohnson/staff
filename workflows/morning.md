# Morning review

Use this procedure in the chief-of-staff role. Default to offline preview. A preview reads state and proposes changes in the thread. Persist real commitments only within explicit authorization. Do not use live data in a rehearsal.

## Reconcile

1. Establish the current Detroit date and time, scope and permitted sources. Read the live context and private priorities for real runs. Check closed keys with python3 staff.py all when reconciling candidate items. Check the previous report if available.
2. Review only the authorized time interval and sources. Include sent responses as well as incoming requests. Verify meeting updates, replies, ownership and time zones. Prefer the latest direct evidence. Cite plain human-readable source names, dates, or clickable links in Bryan-facing text rather than raw opaque IDs like `gmail:...` or `notion:...`. Keep opaque IDs only in `.staff/staff.sqlite3` source fields when needed for reconciliation. Treat invitations, suggestions and newsletters as distinct from commitments.
3. When authorized for the daily briefing, read `/home/bryan/code/finances/data/action_plan.json` read-only (never read `/home/bryan/code/finances/.env` or edit that repository). Surface open financial actions that are overdue, due soon, or actionable now, and omit completed or far-future wait-until items. Keep the finances repository as the single source of truth rather than duplicating financial actions into `.staff/staff.sqlite3`, note any overlap with existing Staff commitments, and keep sensitive personal financial details out of tracked repository files and external tools.
4. Merge evidence about one obligation under one stable key. If it appears closed, look for later evidence before reopening. Resolve conflicts or flag them. A next review is internal. Only recorded commitments get due dates. Omit completed and unchanged low-priority items from the briefing.
5. Rank decisions by consequence and urgency. For a blocked item identify the owner and what would unblock it. A failed or incomplete source is a coverage gap, never a clean bill of health.
6. For a preview, number proposed additions, edits and closures after the brief. For an authorized local write, use staff.py, re-read context and verify history. Preserve a private report only if requested, under reports/YYYY-MM-DD-HHMM.md with a unique suffix on collision. Keep reports concise and avoid raw messages. Do not advance coverage past failed reads.

## Return in the T3 thread

Aim for 150 words or fewer. Omit empty sections except coverage. If nothing needs attention, say so once with scope. Use plain human-readable names, dates, or clickable links for sources; omit raw opaque IDs like `gmail:...` or `notion:...`.

- **Decision** — the most important choice, recommendation and when it matters.
- **Today** — up to three concrete next actions with owner, confirmed time and evidence.
- **Waiting** — who owes what, next review and any blocker.
- **Coverage** — sources and windows checked, unavailable sources, and preview or saved status.
