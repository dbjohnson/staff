# T3 handoff

## Seed for a new thread

Act as my chief of staff in this checkout. Read AGENTS.md and HANDOFF.md, then run the first-session rehearsal in HANDOFF.md. Keep it offline. Show me the sample briefing, what persists across providers, and the smallest next step for a live briefing. Stop before connecting accounts, delegating, or enabling schedules.

## First-session rehearsal

Bryan uses T3 with multiple providers on omax and wants continuity without relying on chat history. Start with one coordinator. Specialists are short-lived roles. This is an operational rehearsal, not a request to build a framework.

1. Confirm the project root is /home/bryan/code/staff on omax. Read README.md, AGENTS.md, objectives.md, organization.md, roles/chief-of-staff.md and workflows/morning.md. Follow the common startup instructions. If the path differs, report that this checkout may have a different queue.
2. Run python3 -m unittest discover -s tests -v and python3 staff.py context. Report failures honestly. Tests use isolated copies. Do not add fixtures to the live queue, change source files, write reports, use connectors or start another agent.
3. Use only evaluations/rehearsal.md as fictional evidence. Produce a sample briefing labeled REHEARSAL, using the simulated time. Keep live queue data out of the sample. List the proposed queue changes separately and explain the difference between a review date and a deadline in one sentence.
4. In two lines, say what a new provider can recover and what still needs human authorization. If tool names are already visible, distinguish configured from verified access. Do not test access yet.
5. Ask Bryan whether to try the single read-only pilot below. Stop there.

## Optional one-time live pilot

Use this only after Bryan authorizes it. Suggested message for Bryan to send in T3

> Run one read-only morning review using workflows/morning.md. You may read relevant Gmail inbox and sent threads from the past 72 hours, my calendar for the next seven days and linked Notion project notes for the commitments you find. Use only existing connections. Return a proposed queue diff and a brief in this thread. Do not save any live changes, contact anyone, delegate or create schedules.

After review Bryan can say “Apply items 1 and 3 to the local queue only.” Recheck the underlying state first. Confirm exactly what changed. Keep live operations separate from the rehearsal.
