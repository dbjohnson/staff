"""Persistent T3 staff directory and synchronous assignments. Python 3.9+."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / '.staff'
ROLES = {
    'briefings': ('Daily Briefings', 'workflows/morning.md'),
    'infrastructure': ('AI Infrastructure', 'roles/ai-infrastructure.md'),
    'operations': ('Personal Operations', 'roles/operations.md'),
    'business': ('Business Development', 'roles/business-development.md'),
    'research': ('Research Director', 'roles/research.md'),
    'engineering': ('Engineering Director', 'roles/engineering.md'),
    'chief': ('⭐ Elin (Chief of Staff)', 'roles/chief-of-staff.md'),
}
SPECIALISTS = tuple(k for k in ROLES if k not in ('chief', 'briefings'))


def clock():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def connect():
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    path = PRIVATE / 'directory.sqlite3'
    require(not PRIVATE.is_symlink() and not path.is_symlink(), 'Unsafe state path')
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE IF NOT EXISTS directory (
            role TEXT PRIMARY KEY, thread TEXT UNIQUE, title TEXT NOT NULL,
            created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assignments (
            ticket TEXT PRIMARY KEY, role TEXT NOT NULL, thread TEXT NOT NULL,
            token TEXT NOT NULL UNIQUE, brief TEXT NOT NULL, state TEXT NOT NULL,
            run TEXT, reply TEXT, created TEXT NOT NULL, updated TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS outstanding ON assignments(thread)
            WHERE state IN ('sending','check','waiting');
    ''')
    return db


def _proc_cmdline(pid):
    try:
        raw = (Path('/proc') / str(pid) / 'cmdline').read_bytes()
    except OSError:
        return []
    return [part.decode('utf-8', errors='replace') for part in raw.split(b'\x00') if part]


def active_cli():
    # Nightly can stage the next build while the current server still owns its DB,
    # and __service-launcher can stay on the boot build after an in-place server update.
    base = Path.home() / '.t3/runtime/versions'
    servers = set()
    active = set()
    if base.is_dir() and Path('/proc').is_dir() and shutil.which('pgrep'):
        result = subprocess.run(['pgrep', '-u', str(os.getuid()), '-x', 't3'],
                                capture_output=True, text=True, timeout=5)
        for pid in result.stdout.split():
            try:
                binary = (Path('/proc') / pid / 'exe').resolve(strict=True)
            except OSError:
                continue
            if binary.name == 't3' and binary.parent.parent == base:
                cmdline = _proc_cmdline(pid)
                sub = cmdline[1] if len(cmdline) > 1 else ''
                if sub == 'serve':
                    servers.add(str(binary))
                if sub != '__service-launcher':
                    active.add(str(binary))
    if servers:
        require(len(servers) <= 1, 'Multiple live T3 servers. Retry when only one server is running.')
        return servers.pop()
    require(len(active) <= 1, 'Multiple live T3 builds. Retry when only the server is running.')
    if active:
        return active.pop()
    return shutil.which('t3') or str(Path.home() / '.t3/bin/t3')


def t3(*argv, prompt=None, timeout=45):
    exe = active_cli()
    p = subprocess.run([exe, 'thread', *argv, '--json'], cwd=ROOT,
                       input=prompt, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f'T3 {argv[0]} exited {p.returncode}. Inspect the thread before retrying. '
                           + p.stderr.strip()[-280:])
    return json.loads(p.stdout)


def inventory():
    rows = t3('list', '--project', str(ROOT))
    if isinstance(rows, dict):
        rows = rows['threads']
    require(isinstance(rows, list), 'Unexpected T3 list response')
    return {r['threadId']: r for r in rows}


def detail(tid, count=1):
    data = t3('show', tid, '--messages', str(count))
    info = data['thread']
    require(info['threadId'] == tid and not info.get('worktreePath')
            and not info.get('archived') and not info.get('readOnly'),
            'Expected a writable, unarchived staff thread in the current checkout')
    return data


def idle(info):
    require(info.get('status') in ('idle','completed') and not info.get('activeRunId')
            and info.get('pendingRequestCount') == 0 and not info.get('pendingQuestionRequestIds')
            and not info.get('blockedOnThreadWait') and not info.get('pendingBackgroundTasks')
            and not info.get('waitingForInput'), 'Thread busy, waiting for input or needs inspection')


def seed(role):
    title, path = ROLES[role]
    return (f'This is the persistent {title} conversation in the staff project. '
            f'Read AGENTS.md, organization.md, ROUTING.md and {path}. '
            'For this initialization only, skip the private queue and private notes. '
            'No integrations, delegation, changes, schedules or outside communication. '
            'Reply in one sentence with your role and responsibility and then wait for Bryan.')


def bootstrap(db, apply, bindings, only=None):
    routes = PRIVATE / 'providers.json'
    models = json.loads(routes.read_text()) if routes.exists() else {}
    require(isinstance(models, dict) and set(models) <= ROLES.keys(), 'Invalid role routing')
    live = inventory()
    for role, (title, path) in ROLES.items():
        if only and role != only:
            continue
        require((ROOT / path).is_file(), 'Missing ' + path)
        row = db.execute('SELECT thread FROM directory WHERE role=?', (role,)).fetchone()
        saved = row['thread'] if row else None
        requested = bindings.get(role)
        if saved:
            require(not requested or requested == saved, f'{role} already bound to {saved}')
            require(saved in live, f'{role} missing from project. Restore thread {saved}, do not duplicate.')
            print('keep', role, saved, live[saved]['title'], flush=True)
            continue
        matches = [tid for tid, x in live.items() if x['title'] == title]
        require(requested or len(matches) < 2, f'Ambiguous title {title}. Use --bind {role}=ID')
        tid = requested or (matches[0] if matches else None)
        if tid:
            require(tid in live, 'Binding must point to a current staff project thread')
            require(not matches or tid in matches, 'Conflicting title in project')
            detail(tid)
            print('adopt', role, tid, live[tid]['title'], flush=True)
            if apply:
                with db:
                    if row:
                        db.execute('UPDATE directory SET thread=? WHERE role=? AND thread IS NULL', (tid, role))
                    else:
                        db.execute('INSERT INTO directory VALUES (?,?,?,?)', (role, tid, title, clock()))
            continue
        require(not row, f'Creation pending for {role}. Check T3 then bind the existing thread.')
        args = []
        if role in models:
            route = models[role]
            require(all(isinstance(route.get(k), str) and route[k] for k in ('provider','model')),
                    f'Incomplete route for {role}')
            args = ['--provider', route['provider'], '--model', route['model']]
        print('create', title, *args, flush=True)
        if not apply:
            continue
        # Reserve before the network call. A lost response must not cause another launch.
        with db:
            db.execute('INSERT INTO directory VALUES (?,NULL,?,?)', (role, title, clock()))
        result = t3('start', str(ROOT), '-', '--title', title, *args, prompt=seed(role), timeout=90)
        tid = result['threadId']
        require(bool(tid), 'No T3 thread ID')
        with db:
            db.execute('UPDATE directory SET thread=? WHERE role=? AND thread IS NULL', (tid, role))
        print('registered', role, tid, flush=True)


def dispatch(db, ticket, role, brief, timeout):
    require(role in SPECIALISTS, 'Select a specialist')
    require(re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', ticket), 'Use a unique lower-case ticket slug')
    require(0 < len(brief.strip()) <= 8000, 'Expected a brief of 1-8000 characters')
    row = db.execute('SELECT thread FROM directory WHERE role=?', (role,)).fetchone()
    require(row and row[0], 'Role has no thread')
    tid = row[0]
    live = inventory()
    require(tid in live and not live[tid].get('waitingForInput'), 'Missing or awaiting an answer')
    info = detail(tid)['thread']
    idle(info)
    token = uuid.uuid4().hex
    marker = f'[staff:{token}]'
    prompt = (f'{marker} Assignment {ticket} for {ROLES[role][0]}. Read {ROLES[role][1]} and ROUTING.md. '
              'Use only the authorized inputs in the brief. No side effects or further delegation. '
              'Reply in this thread with findings, supporting evidence and gaps. '
              f'Begin your final reply with {marker} so the chief can recover it.\n\n{brief}')
    with db:
        db.execute('INSERT INTO assignments VALUES (?,?,?,?,?,?,NULL,NULL,?,?)',
                   (ticket, role, tid, token, brief, 'sending', clock(), clock()))
    # A synchronous reply returns directly into the invoking chief's tool output.
    try:
        ans = t3('send', tid, '-', '--wait', prompt=prompt, timeout=timeout)
        require(ans['threadId'] == tid and ans['status'] == 'completed'
                and ans.get('runId') and (ans.get('reply') or '').strip(),
                'No confirmed reply to assignment')
        with db:
            db.execute("UPDATE assignments SET state='returned',run=?,reply=?,updated=? WHERE ticket=?",
                       (ans['runId'], ans['reply'], clock(), ticket))
    except BaseException:
        with db:
            db.execute("UPDATE assignments SET state='check',updated=? WHERE ticket=?", (clock(), ticket))
        raise
    return get(db, ticket)


def get(db, ticket):
    row = db.execute('SELECT * FROM assignments WHERE ticket=?', (ticket,)).fetchone()
    require(row, 'Unknown assignment')
    return dict(row)


def collect(db, ticket):
    job = get(db, ticket)
    if job['state'] in ('returned','abandoned'):
        return job
    tid = job['thread']
    require(tid in inventory(), 'Thread no longer in this project')
    data = detail(tid, 50)
    idle(data['thread'])
    marker = '[staff:' + job['token'] + ']'
    msgs = data['messages']
    runs = {m['runId'] for m in msgs if m['role']=='user' and m['text'].startswith(marker) and m.get('runId')}
    replies = [m for m in msgs if m['role']=='assistant' and m.get('runId') in runs
               and m['text'].strip().startswith(marker)]
    require(len(runs)==1 and len(replies)==1 and not data.get('error'),
            'No unambiguous matching result. Inspect the original thread. No message was resent.')
    m = replies[0]
    with db:
        db.execute("""UPDATE assignments SET state='returned',run=?,reply=?,updated=?
                      WHERE ticket=? AND state IN ('sending','check','waiting')""",
                   (m['runId'], m['text'], clock(), ticket))
    return get(db, ticket)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest='command', required=True)
    b = subs.add_parser('bootstrap', help='Preview by default. --apply launches missing threads.')
    b.add_argument('--apply', action='store_true')
    b.add_argument('--bind', action='append', default=[], metavar='ROLE=THREAD_ID')
    b.add_argument('--only', choices=ROLES)
    subs.add_parser('directory')
    subs.add_parser('jobs')
    d = subs.add_parser('dispatch')
    d.add_argument('ticket')
    d.add_argument('role', choices=SPECIALISTS)
    d.add_argument('brief', help='Use - to read from stdin')
    d.add_argument('--timeout', type=int, default=600)
    for cmd in ('collect', 'abandon'):
        subs.add_parser(cmd).add_argument('ticket')
    args = p.parse_args()
    with closing(connect()) as db:
        if args.command == 'bootstrap':
            binds = dict(a.split('=',1) for a in args.bind)
            require(set(binds) <= ROLES.keys() and all(binds.values()), 'Invalid role binding')
            return bootstrap(db, args.apply, binds, args.only)
        if args.command == 'directory':
            live = inventory()
            result = []
            for row in db.execute('SELECT * FROM directory ORDER BY role'):
                item = live.get(row['thread'], {})
                result.append({**dict(row), **{k:item.get(k) for k in
                              ('title','providerInstanceId','model','status','waitingForInput')}})
        elif args.command == 'jobs':
            result = [dict(r) for r in db.execute(
                'SELECT ticket,role,state,updated FROM assignments ORDER BY updated DESC LIMIT 50')]
        elif args.command == 'dispatch':
            result = dispatch(db, args.ticket, args.role,
                              sys.stdin.read() if args.brief == '-' else args.brief, args.timeout)
        elif args.command == 'collect':
            result = collect(db, args.ticket)
        else:
            with db:
                cur = db.execute("""UPDATE assignments SET state='abandoned',updated=?
                                WHERE ticket=? AND state IN ('check','sending','waiting')""",
                                (clock(), args.ticket))
                require(cur.rowcount == 1, 'Expected one unresolved ticket')
            result = get(db, args.ticket)
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (KeyError, ValueError, RuntimeError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as e:
        sys.exit(str(e))
