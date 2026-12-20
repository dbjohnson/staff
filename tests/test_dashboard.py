"""Offline tests for the read-only local staff dashboard."""
from contextlib import closing
from datetime import datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from zoneinfo import ZoneInfo

import dashboard

TZ = ZoneInfo('America/Detroit')


def create_staff_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE items (
                key TEXT PRIMARY KEY, action TEXT NOT NULL, owner TEXT NOT NULL,
                status TEXT NOT NULL, due TEXT, review_on TEXT, source TEXT NOT NULL,
                updated TEXT NOT NULL
            );
            CREATE TABLE events (
                id INTEGER PRIMARY KEY, key TEXT NOT NULL, reason TEXT NOT NULL,
                snapshot TEXT NOT NULL
            );
        ''')
        db.commit()


def create_directory_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE directory (
                role TEXT PRIMARY KEY, thread TEXT UNIQUE, title TEXT NOT NULL,
                created TEXT NOT NULL
            );
            CREATE TABLE assignments (
                ticket TEXT PRIMARY KEY, role TEXT NOT NULL, thread TEXT NOT NULL,
                token TEXT NOT NULL UNIQUE, brief TEXT NOT NULL, state TEXT NOT NULL,
                run TEXT, reply TEXT, created TEXT NOT NULL, updated TEXT NOT NULL
            );
        ''')
        db.commit()


class DashboardTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.server = dashboard.create_server('127.0.0.1', 0, root=self.root, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        )
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request(method, path, body=body)
            resp = conn.getresponse()
            raw = resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, headers, raw.decode('utf-8', errors='replace')
        finally:
            conn.close()

    def assertSecurityHeaders(self, headers):
        csp = headers.get('content-security-policy', '')
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertEqual(headers.get('cache-control'), 'no-store')

    def test_missing_and_empty_staff_creates_no_files(self):
        status, headers, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('Read-only', body)
        self.assertIn('America/Detroit', body)
        self.assertIn('No commitments database found', body)
        self.assertFalse((self.root / '.staff').exists())
        self.assertEqual(list(self.root.iterdir()), [])

        # Empty .staff/ directory still creates no database files.
        (self.root / '.staff').mkdir()
        status, headers, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertEqual(list((self.root / '.staff').iterdir()), [])

        # Empty 0-byte database files without tables render gracefully.
        (self.root / '.staff/staff.sqlite3').touch()
        (self.root / '.staff/directory.sqlite3').touch()
        status, _, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('No commitments recorded yet', body)

    def test_health_style_and_head(self):
        status, headers, body = self.request('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertEqual(json.loads(body), {'status': 'ok', 'read_only': True})

        h_status, h_headers, h_body = self.request('HEAD', '/api/health')
        self.assertEqual(h_status, 200)
        self.assertSecurityHeaders(h_headers)
        self.assertEqual(h_body, '')
        self.assertEqual(int(h_headers['content-length']), len(body.encode('utf-8')))

        s_status, s_headers, s_body = self.request('GET', '/style.css')
        self.assertEqual(s_status, 200)
        self.assertSecurityHeaders(s_headers)
        self.assertIn('text/css', s_headers['content-type'])
        self.assertIn('.topbar', s_body)

    def test_commitments_and_item_history(self):
        today = datetime.now(TZ).date()
        yesterday = (today - timedelta(days=1)).isoformat()
        today_iso = today.isoformat()
        next_week = (today + timedelta(days=7)).isoformat()

        db_path = self.root / '.staff/staff.sqlite3'
        create_staff_db(db_path)
        with closing(sqlite3.connect(db_path)) as db:
            items = [
                ('budget-signoff', 'Approve Q2 budget', 'Bryan', 'decision', yesterday, None, 'email-12', '2026-12-19T15:00:00+00:00'),
                ('spec-review', 'Check API design', 'Alex', 'open', None, today_iso, 'doc-3', '2026-12-19T16:00:00+00:00'),
                ('vendor-quote', 'Await pricing update', 'Jordan', 'waiting', next_week, next_week, 'note-8', '2026-12-19T17:00:00+00:00'),
                ('old-task', 'Archive draft', 'Bryan', 'done', yesterday, None, 'note-1', '2026-12-18T12:00:00+00:00'),
            ]
            db.executemany('INSERT INTO items VALUES (?,?,?,?,?,?,?,?)', items)
            snap1 = json.dumps({
                'key': 'budget-signoff', 'action': 'Draft Q2 budget', 'owner': 'Bryan',
                'status': 'open', 'due': None, 'review_on': yesterday,
                'source': 'email-10', 'updated': '2026-12-18T10:00:00+00:00',
            })
            snap2 = json.dumps({
                'key': 'budget-signoff', 'action': 'Approve Q2 budget', 'owner': 'Bryan',
                'status': 'decision', 'due': yesterday, 'review_on': None,
                'source': 'email-12', 'updated': '2026-12-19T15:00:00+00:00',
            })
            db.execute('INSERT INTO events (key, reason, snapshot) VALUES (?,?,?)', ('budget-signoff', 'created', snap1))
            db.execute('INSERT INTO events (key, reason, snapshot) VALUES (?,?,?)', ('budget-signoff', 'deadline confirmed', snap2))
            db.commit()

        status, headers, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('/item/budget-signoff', body)
        self.assertIn('/item/spec-review', body)
        self.assertIn('/item/vendor-quote', body)
        self.assertIn('Overdue', body)
        self.assertIn('Today', body)
        self.assertIn('Confirmed due', body)
        self.assertIn('Internal review', body)
        self.assertIn('Closed commitments (1)', body)
        self.assertIn('old-task', body)

        status, headers, detail = self.request('GET', '/item/budget-signoff')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('Approve Q2 budget', detail)
        self.assertIn('Audit history', detail)
        self.assertIn('created', detail)
        self.assertIn('deadline confirmed', detail)
        self.assertIn('Draft Q2 budget', detail)

        status, _, _ = self.request('GET', '/item/does-not-exist')
        self.assertEqual(status, 404)

    def test_directory_and_job_detail(self):
        db_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(db_path)
        with closing(sqlite3.connect(db_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('engineering', 'thr_eng_01', 'Engineering Director', '2026-12-19T18:00:00+00:00'),
            )
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('research', None, 'Research Director', '2026-12-19T18:05:00+00:00'),
            )
            db.execute(
                'INSERT INTO assignments VALUES (?,?,?,?,?,?,?,?,?,?)',
                (
                    'smoke-test', 'engineering', 'thr_eng_01', 'tok123',
                    'Inspect staff.py only.', 'returned', 'run_99',
                    '## Findings\n\n- Verified `review_on` field.',
                    '2026-12-19T18:10:00+00:00', '2026-12-19T18:12:00+00:00',
                ),
            )
            db.commit()

        status, headers, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('Engineering Director', body)
        self.assertIn('thr_eng_01', body)
        self.assertIn('Pending', body)
        self.assertIn('/job/smoke-test', body)

        status, headers, detail = self.request('GET', '/job/smoke-test')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('Inspect staff.py only.', detail)
        self.assertIn('<h2>Findings</h2>', detail)
        self.assertIn('<code>review_on</code>', detail)
        self.assertIn('run_99', detail)

        status, _, _ = self.request('GET', '/job/missing-ticket')
        self.assertEqual(status, 404)

    def test_priorities_and_note_rendering(self):
        (self.root / '.staff').mkdir(parents=True)
        (self.root / '.staff/priorities.md').write_text(
            '# Priorities\n\n- **Focus**: Ship dashboard\n- Review `staff.py`\n',
            encoding='utf-8',
        )
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / 'weekly.md').write_text(
            '# Weekly plan\n\n> Keep it simple.\n\n1. First item\n2. Second item\n\n'
            'See [example](https://example.com/path?a=1&b=2) for details.\n',
            encoding='utf-8',
        )
        (notes_dir / 'ignore.txt').write_text('not markdown', encoding='utf-8')

        status, _, home = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('<strong>Focus</strong>', home)
        self.assertIn('<code>staff.py</code>', home)
        self.assertIn('/note/weekly.md', home)
        self.assertNotIn('ignore.txt', home)

        status, headers, note_body = self.request('GET', '/note/weekly.md')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('<h1>Weekly plan</h1>', note_body)
        self.assertIn('<blockquote><p>Keep it simple.</p></blockquote>', note_body)
        self.assertIn('<ol><li>First item</li><li>Second item</li></ol>', note_body)
        self.assertIn('href="https://example.com/path?a=1&amp;b=2"', note_body)

        status, _, _ = self.request('GET', '/note/missing.md')
        self.assertEqual(status, 404)

    def test_xss_escaping_in_sqlite_and_markdown(self):
        db_path = self.root / '.staff/staff.sqlite3'
        create_staff_db(db_path)
        payload = '<script>alert("xss")</script>'
        img_payload = '<img src=x onerror=alert(1)>'
        with closing(sqlite3.connect(db_path)) as db:
            db.execute(
                'INSERT INTO items VALUES (?,?,?,?,?,?,?,?)',
                ('xss-item', payload, img_payload, 'open', None, None, '"><svg onload=alert(2)>', '2026-12-19T18:00:00+00:00'),
            )
            snap = json.dumps({
                'key': 'xss-item', 'action': payload, 'owner': img_payload,
                'status': 'open', 'due': None, 'review_on': None,
                'source': 'src', 'updated': '2026-12-19T18:00:00+00:00',
            })
            db.execute('INSERT INTO events (key, reason, snapshot) VALUES (?,?,?)', ('xss-item', payload, snap))
            db.commit()

        dir_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(dir_path)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('engineering', 'thr_1', payload, '2026-12-19T18:00:00+00:00'),
            )
            db.execute(
                'INSERT INTO assignments VALUES (?,?,?,?,?,?,?,?,?,?)',
                ('xss-job', 'engineering', 'thr_1', 'tok_x', payload, 'returned', 'r1',
                 f'{payload}\n[bad](javascript:alert(1))',
                 '2026-12-19T18:00:00+00:00', '2026-12-19T18:01:00+00:00'),
            )
            db.commit()

        (self.root / '.staff/priorities.md').write_text(
            f'# {payload}\n\n[click](javascript:alert(1))\n**{img_payload}**\n',
            encoding='utf-8',
        )
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / 'xss.md').write_text(
            f'{payload}\n\n{img_payload}\n[evil](javascript:alert(9))\n',
            encoding='utf-8',
        )

        for route in ('/', '/item/xss-item', '/job/xss-job', '/note/xss.md'):
            status, headers, body = self.request('GET', route)
            self.assertEqual(status, 200, route)
            self.assertSecurityHeaders(headers)
            self.assertNotIn('<script>', body, route)
            self.assertNotIn('<img ', body, route)
            self.assertNotIn('<svg ', body, route)
            self.assertNotIn('href="javascript:', body, route)
            self.assertIn('&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;', body, route)

    def test_path_traversal_rejection(self):
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / 'sub').mkdir()
        (notes_dir / 'sub/nested.md').write_text('nested secret', encoding='utf-8')
        (self.root / 'outside.md').write_text('outside secret', encoding='utf-8')
        (notes_dir / 'plain.txt').write_text('plain text', encoding='utf-8')

        bad_paths = [
            '/note/../../outside.md',
            '/note/..%2F..%2Foutside.md',
            '/note/%2e%2e%2f%2e%2e%2foutside.md',
            '/note/%2e%2e%5coutside.md',
            '/note/sub/nested.md',
            '/note/sub%2Fnested.md',
            '/note/plain.txt',
            '/note/.md',
            '/note/..',
            '/item/..',
            '/item/%2e%2e',
            '/item/..%5csecret',
            '/item/a%2fb',
            '/item/a%00b',
            '/job/..',
            '/job/%2e%2e',
            '/job/..%5csecret',
            '/job/a%2fb',
            '/job/a%00b',
        ]
        for path in bad_paths:
            status, headers, body = self.request('GET', path)
            self.assertEqual(status, 400, f'Expected 400 for {path}, got {status}')
            self.assertSecurityHeaders(headers)
            self.assertNotIn('outside secret', body)
            self.assertNotIn('nested secret', body)
            self.assertNotIn('plain text', body)

    def test_symlink_rejection(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        outside_dir = Path(outside.name)
        secret_file = outside_dir / 'secret.md'
        secret_file.write_text('TOP_SECRET_VALUE', encoding='utf-8')

        # 1. Symlinked note inside memory/private/
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / 'good.md').write_text('Safe note', encoding='utf-8')
        (notes_dir / 'link.md').symlink_to(secret_file)

        status, _, home = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('/note/good.md', home)
        self.assertNotIn('/note/link.md', home)
        self.assertNotIn('TOP_SECRET_VALUE', home)

        status, headers, body = self.request('GET', '/note/link.md')
        self.assertEqual(status, 403)
        self.assertSecurityHeaders(headers)
        self.assertNotIn('TOP_SECRET_VALUE', body)

        # 2. Symlinked priorities.md
        (self.root / '.staff').mkdir()
        prio_link = self.root / '.staff/priorities.md'
        prio_link.symlink_to(secret_file)
        status, _, body = self.request('GET', '/')
        self.assertEqual(status, 403)
        self.assertNotIn('TOP_SECRET_VALUE', body)
        prio_link.unlink()

        # 3. Symlinked staff.sqlite3
        ext_staff_db = outside_dir / 'ext_staff.sqlite3'
        create_staff_db(ext_staff_db)
        staff_link = self.root / '.staff/staff.sqlite3'
        staff_link.symlink_to(ext_staff_db)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/item/any')
        self.assertEqual(status, 403)
        staff_link.unlink()

        # 3b. Symlinked SQLite companion (-wal)
        real_staff_db = self.root / '.staff/staff.sqlite3'
        create_staff_db(real_staff_db)
        wal_link = self.root / '.staff/staff.sqlite3-wal'
        wal_link.symlink_to(secret_file)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/item/any')
        self.assertEqual(status, 403)
        wal_link.unlink()
        real_staff_db.unlink()

        # 4. Symlinked directory.sqlite3
        ext_dir_db = outside_dir / 'ext_dir.sqlite3'
        create_directory_db(ext_dir_db)
        dir_link = self.root / '.staff/directory.sqlite3'
        dir_link.symlink_to(ext_dir_db)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/job/any')
        self.assertEqual(status, 403)
        dir_link.unlink()

        # 5. Symlinked .staff directory
        (self.root / '.staff').rmdir()
        (self.root / '.staff').symlink_to(outside_dir)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)
        (self.root / '.staff').unlink()

        # 6. Symlinked memory/private directory
        (notes_dir / 'good.md').unlink()
        (notes_dir / 'link.md').unlink()
        notes_dir.rmdir()
        notes_dir.symlink_to(outside_dir)
        status, _, body = self.request('GET', '/note/secret.md')
        self.assertEqual(status, 403)
        self.assertNotIn('TOP_SECRET_VALUE', body)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)

    def test_host_validation(self):
        self.assertEqual(dashboard.validate_host('127.0.0.1'), '127.0.0.1')
        self.assertEqual(dashboard.validate_host('127.0.1.2'), '127.0.1.2')
        self.assertEqual(dashboard.validate_host('localhost'), '127.0.0.1')
        self.assertEqual(dashboard.validate_host('::1'), '::1')
        self.assertEqual(dashboard.validate_host('100.107.36.3'), '100.107.36.3')
        self.assertEqual(dashboard.validate_host('100.64.0.1'), '100.64.0.1')
        self.assertEqual(dashboard.validate_host('100.127.255.254'), '100.127.255.254')

        rejected = [
            '0.0.0.0',
            '::',
            '192.168.1.5',
            '10.0.0.1',
            '100.63.255.255',
            '100.128.0.0',
            '8.8.8.8',
            'example.com',
            '::ffff:127.0.0.1',
            '::1%eth0',
            '',
        ]
        for host in rejected:
            with self.assertRaises(ValueError, msg=f'Host {host!r} should be rejected'):
                dashboard.validate_host(host)

        # CLI refuses unsafe host before binding.
        repo_root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, str(repo_root / 'dashboard.py'), '--host', '0.0.0.0', '--root', str(self.root)],
            capture_output=True, text=True, timeout=5,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('Refusing unsafe bind host', proc.stderr)

    def test_method_not_allowed(self):
        for method in ('POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'):
            status, headers, _ = self.request(method, '/', body='x=1')
            self.assertEqual(status, 405, method)
            self.assertEqual(headers.get('allow'), 'GET, HEAD')
            self.assertSecurityHeaders(headers)

        status, headers, _ = self.request('POST', '/api/health', body='{}')
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('allow'), 'GET, HEAD')
        self.assertSecurityHeaders(headers)

    def test_readonly_sqlite_behavior(self):
        missing_path = self.root / '.staff/staff.sqlite3'
        self.assertIsNone(dashboard.open_readonly_db(missing_path))
        self.assertFalse(missing_path.exists())

        create_staff_db(missing_path)
        conn = dashboard.open_readonly_db(missing_path)
        self.assertIsNotNone(conn)
        with closing(conn):
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute(
                    'INSERT INTO items VALUES (?,?,?,?,?,?,?,?)',
                    ('ro-test', 'Fail write', 'Bryan', 'open', None, None, 'src', '2026-12-19T18:00:00+00:00'),
                )
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute('CREATE TABLE should_fail (x TEXT)')

    def test_unreadable_db_and_escaped_event_id(self):
        # Text event IDs containing HTML must be escaped cleanly.
        db_path = self.root / '.staff/staff.sqlite3'
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db_path)) as db:
            db.executescript('''
                CREATE TABLE items (
                    key TEXT PRIMARY KEY, action TEXT NOT NULL, owner TEXT NOT NULL,
                    status TEXT NOT NULL, due TEXT, review_on TEXT, source TEXT NOT NULL,
                    updated TEXT NOT NULL
                );
                CREATE TABLE events (
                    id TEXT PRIMARY KEY, key TEXT NOT NULL, reason TEXT NOT NULL,
                    snapshot TEXT NOT NULL
                );
            ''')
            db.execute(
                'INSERT INTO items VALUES (?,?,?,?,?,?,?,?)',
                ('ev-xss', 'Check escaping', 'Bryan', 'open', None, None, 'src', '2026-12-19T18:00:00+00:00'),
            )
            db.execute(
                'INSERT INTO events VALUES (?,?,?,?)',
                ('<script>alert(7)</script>', 'ev-xss', 'created', '{}'),
            )
            db.commit()

        status, headers, body = self.request('GET', '/item/ev-xss')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertNotIn('<script>alert(7)</script>', body)
        self.assertIn('&lt;script&gt;alert(7)&lt;/script&gt;', body)

        # Unreadable database and unreadable note return structured responses, not dropped connections.
        if os.geteuid() != 0:
            db_path.chmod(0o000)
            self.addCleanup(lambda: db_path.chmod(0o600) if db_path.exists() else None)
            status, headers, body = self.request('GET', '/')
            self.assertEqual(status, 200)
            self.assertSecurityHeaders(headers)
            self.assertIn('Could not read staff.sqlite3', body)

            status, headers, _ = self.request('GET', '/item/ev-xss')
            self.assertEqual(status, 500)
            self.assertSecurityHeaders(headers)
            db_path.chmod(0o600)

            notes_dir = self.root / 'memory/private'
            notes_dir.mkdir(parents=True, exist_ok=True)
            locked = notes_dir / 'locked.md'
            locked.write_text('secret', encoding='utf-8')
            locked.chmod(0o000)
            self.addCleanup(lambda: locked.chmod(0o600) if locked.exists() else None)
            status, headers, _ = self.request('GET', '/note/locked.md')
            self.assertEqual(status, 500)
            self.assertSecurityHeaders(headers)
            locked.chmod(0o600)


if __name__ == '__main__':
    unittest.main()
