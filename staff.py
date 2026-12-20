"""Local commitment ledger. No network, provider SDKs or background services."""
import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo('America/Detroit')
STATES = ('open', 'waiting', 'decision', 'done', 'dropped')


def nonempty(s):
    if not s.strip():
        raise argparse.ArgumentTypeError('expected nonempty text')
    return s.strip()


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('context', help='Open items, decisions and waiting items')
    sub.add_parser('all', help='Include closed items')
    for name in ('add', 'update', 'history'):
        cmd = sub.add_parser(name)
        cmd.add_argument('key', type=nonempty, help='Stable lower-case slug, e.g. project-review')
        if name == 'history':
            continue
        cmd.add_argument('--action', type=nonempty, required=name == 'add')
        cmd.add_argument('--source', type=nonempty, required=True, help='Short evidence reference')
        cmd.add_argument('--owner', type=nonempty, required=name == 'add')
        cmd.add_argument('--status', choices=STATES if name == 'update' else STATES[:3])
        cmd.add_argument('--due', help='Confirmed date YYYY-MM-DD or clear')
        cmd.add_argument('--check', help='Next review YYYY-MM-DD or clear')
        if name == 'update':
            cmd.add_argument('--reason', type=nonempty, required=True)
    args = p.parse_args()
    if hasattr(args, 'key') and not re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', args.key):
        p.error('use a stable slug of 1-80 lower-case letters, numbers or hyphens')
    for field in ('due', 'check'):
        value = getattr(args, field, None)
        if value is not None and value != 'clear':
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                p.error(f'invalid {field} date, use YYYY-MM-DD or clear')
    return args


def execute(db, args):
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS items (
        key TEXT PRIMARY KEY, action TEXT NOT NULL, owner TEXT NOT NULL,
        status TEXT NOT NULL, due TEXT, review_on TEXT, source TEXT NOT NULL,
        updated TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY, key TEXT NOT NULL, reason TEXT NOT NULL,
        snapshot TEXT NOT NULL)''')
    today = datetime.now(TZ).date().isoformat()
    if args.command in ('context', 'all'):
        where = '' if args.command == 'all' else "WHERE status NOT IN ('done','dropped')"
        rows = db.execute(f'''SELECT * FROM items {where} ORDER BY
            min(coalesce(due,'9999-12-31'),coalesce(review_on,'9999-12-31')), key''')
        return dict(today=today, timezone=str(TZ), items=[dict(r) for r in rows])
    if args.command == 'history':
        rows = db.execute('SELECT * FROM events WHERE key=? ORDER BY id', (args.key,))
        return [dict(reason=r['reason'], item=json.loads(r['snapshot'])) for r in rows]

    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT * FROM items WHERE key=?', (args.key,)).fetchone()
    if args.command == 'add' and row:
        raise SystemExit('Key exists. Check history and use update only for a real change.')
    if args.command == 'update' and not row:
        raise SystemExit('Unknown key. Check all items first.')
    item = dict(row) if row else dict(key=args.key, status='open', due=None, review_on=None)
    for field in ('action', 'owner', 'source', 'status', 'due', 'check'):
        value = getattr(args, field)
        if value is not None:
            name = 'review_on' if field == 'check' else field
            item[name] = None if field in ('due', 'check') and value == 'clear' else value
    if row and item == dict(row):
        return item
    item['updated'] = datetime.now(timezone.utc).isoformat()
    db.execute('''INSERT OR REPLACE INTO items
        (key, action, owner, status, due, review_on, source, updated)
        VALUES (:key,:action,:owner,:status,:due,:review_on,:source,:updated)''', item)
    db.execute('INSERT INTO events (key,reason,snapshot) VALUES (?,?,?)',
               (args.key, getattr(args, 'reason', 'created'), json.dumps(item)))
    return item


def main():
    args = parse()
    os.umask(0o077)
    folder = ROOT / '.staff'
    folder.mkdir(exist_ok=True, mode=0o700)
    path = folder / 'staff.sqlite3'
    if folder.is_symlink() or path.is_symlink():
        raise SystemExit('Refusing symlinked staff storage')
    with closing(sqlite3.connect(path, timeout=10)) as db:
        with db:
            result = execute(db, args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
