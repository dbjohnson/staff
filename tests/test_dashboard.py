"""Offline tests for the local staff dashboard (writable and read-only modes)."""
from contextlib import closing
from datetime import datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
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
        self.t3_calls = []
        self.t3_handler = self._default_fake_t3
        self.calendar_calls = []
        self.calendar_handler = self._default_fake_calendar
        self.ntfy_calls = []
        self.ntfy_handler = self._default_fake_ntfy
        self.server = self._start_server(read_only=False)
        self.port = self.server.server_address[1]

    def _default_fake_t3(self, argv, cwd, prompt=None, timeout=20):
        raise dashboard.T3UnavailableError('No fake T3 response configured.')

    def _dispatch_fake_t3(self, argv, cwd, prompt=None, timeout=20):
        self.t3_calls.append({'argv': list(argv), 'cwd': str(cwd), 'prompt': prompt, 'timeout': timeout})
        return self.t3_handler(argv, cwd, prompt=prompt, timeout=timeout)

    def _default_fake_calendar(self, root, window_days=10):
        raise dashboard.CalendarSyncError('No fake calendar runner configured.')

    def _dispatch_fake_calendar(self, root, window_days=10):
        self.calendar_calls.append({'root': str(root), 'window_days': window_days})
        return self.calendar_handler(root, window_days=window_days)

    def _default_fake_ntfy(self, **kwargs):
        return {'ok': True, 'status': 200}

    def _dispatch_fake_ntfy(self, **kwargs):
        self.ntfy_calls.append(dict(kwargs))
        return self.ntfy_handler(**kwargs)

    def _start_server(self, read_only=False, allow_dirs=None):
        server = dashboard.create_server(
            '127.0.0.1', 0, root=self.root, quiet=True,
            read_only=read_only,
            t3_runner=self._dispatch_fake_t3,
            allow_dirs=[self.root] if allow_dirs is None else allow_dirs,
            calendar_sync_runner=self._dispatch_fake_calendar,
            ntfy_sender=self._dispatch_fake_ntfy,
        )
        thread = threading.Thread(
            target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        )
        thread.start()

        def _stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(_stop)
        return server

    def request(self, method, path, body=None, headers=None, port=None):
        target_port = self.port if port is None else port
        conn = http.client.HTTPConnection('127.0.0.1', target_port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, raw.decode('utf-8', errors='replace')
        finally:
            conn.close()

    def post_json(self, path, payload, csrf=True, extra_headers=None, port=None, server=None):
        srv = self.server if server is None else server
        target_port = srv.server_address[1] if port is None else port
        hdrs = {'Content-Type': 'application/json'}
        if csrf is True:
            hdrs['X-CSRF-Token'] = srv.csrf_token
        elif isinstance(csrf, str):
            hdrs['X-CSRF-Token'] = csrf
        if extra_headers:
            hdrs.update(extra_headers)
        return self.request('POST', path, body=json.dumps(payload), headers=hdrs, port=target_port)

    def assertSecurityHeaders(self, headers):
        csp = headers.get('content-security-policy', '')
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("style-src 'self'", csp)
        self.assertIn("frame-src 'self'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertNotIn('unsafe-inline', csp)
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertEqual(headers.get('cache-control'), 'no-store')

    def test_missing_and_empty_staff_creates_no_files(self):
        status, headers, body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertNotIn('>Interactive<', body)
        self.assertIn('data-read-only="false"', body)
        self.assertRegex(body, r'\b\d{1,2}:\d{2} [AP]M\b')
        self.assertIn('America/Detroit', body)
        self.assertIn('No commitments database found', body)
        self.assertFalse((self.root / '.staff').exists())
        self.assertEqual(list(self.root.iterdir()), [])

        # Read-only server on empty root also creates no files and shows Read-only badge.
        ro_server = self._start_server(read_only=True)
        ro_status, ro_headers, ro_body = self.request('GET', '/', port=ro_server.server_address[1])
        self.assertEqual(ro_status, 200)
        self.assertSecurityHeaders(ro_headers)
        self.assertIn('Read-only', ro_body)
        self.assertFalse((self.root / '.staff').exists())

        # Empty .staff/ directory creates no database files.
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

    def test_health_style_app_js_and_head(self):
        status, headers, body = self.request('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertEqual(json.loads(body), {'status': 'ok', 'read_only': False})

        ro_server = self._start_server(read_only=True)
        ro_status, ro_headers, ro_body = self.request(
            'GET', '/api/health', port=ro_server.server_address[1]
        )
        self.assertEqual(ro_status, 200)
        self.assertSecurityHeaders(ro_headers)
        self.assertEqual(json.loads(ro_body), {'status': 'ok', 'read_only': True})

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

        j_status, j_headers, j_body = self.request('GET', '/app.js')
        self.assertEqual(j_status, 200)
        self.assertSecurityHeaders(j_headers)
        self.assertIn('application/javascript', j_headers['content-type'])
        self.assertIn('X-CSRF-Token', j_body)
        self.assertIn('chat-working-elapsed', j_body)
        self.assertNotIn('Message received.', j_body)
        self.assertIn('favicon-unread.svg', j_body)
        self.assertIn('favicon-unread.png', j_body)
        self.assertIn('updateTabBadge', j_body)
        self.assertIn('staff-pulse', s_body)

        # Favicons (SVG, PNG, ICO, plus unread badge variants) and HTML head links
        svg_status, svg_headers, svg_body = self.request('GET', '/favicon.svg')
        self.assertEqual(svg_status, 200)
        self.assertSecurityHeaders(svg_headers)
        self.assertIn('image/svg+xml', svg_headers['content-type'])
        self.assertIn('<svg', svg_body)

        usvg_status, usvg_headers, usvg_body = self.request('GET', '/favicon-unread.svg')
        self.assertEqual(usvg_status, 200)
        self.assertSecurityHeaders(usvg_headers)
        self.assertIn('image/svg+xml', usvg_headers['content-type'])
        self.assertIn('<svg', usvg_body)
        self.assertIn('<circle', usvg_body)

        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request('GET', '/favicon.png')
            png_resp = conn.getresponse()
            png_bytes = png_resp.read()
            self.assertEqual(png_resp.status, 200)
            self.assertEqual(png_resp.getheader('Content-Type'), 'image/png')
            self.assertTrue(png_bytes.startswith(b'\x89PNG\r\n\x1a\n'))

            conn.request('GET', '/favicon-unread.png')
            upng_resp = conn.getresponse()
            upng_bytes = upng_resp.read()
            self.assertEqual(upng_resp.status, 200)
            self.assertEqual(upng_resp.getheader('Content-Type'), 'image/png')
            self.assertTrue(upng_bytes.startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertNotEqual(png_bytes, upng_bytes)

            conn.request('GET', '/favicon.ico')
            ico_resp = conn.getresponse()
            ico_bytes = ico_resp.read()
            self.assertEqual(ico_resp.status, 200)
            self.assertEqual(ico_resp.getheader('Content-Type'), 'image/x-icon')
            self.assertTrue(ico_bytes.startswith(b'\x00\x00\x01\x00'))

            conn.request('GET', '/apple-touch-icon.png')
            ati_resp = conn.getresponse()
            ati_bytes = ati_resp.read()
            self.assertEqual(ati_resp.status, 200)
            self.assertEqual(ati_resp.getheader('Content-Type'), 'image/png')
            self.assertTrue(ati_bytes.startswith(b'\x89PNG\r\n\x1a\n'))
            # IHDR width/height = 180x180, color type 2 (opaque RGB)
            w, h, _bd, ctype = struct.unpack('>IIBB', ati_bytes[16:26])
            self.assertEqual((w, h, ctype), (180, 180, 2))
        finally:
            conn.close()

        _, _, home_html = self.request('GET', '/')
        self.assertIn('id="favicon-svg"', home_html)
        self.assertIn('id="favicon-png"', home_html)
        self.assertIn('href="/favicon.svg"', home_html)
        self.assertIn('href="/favicon.png"', home_html)
        self.assertIn('sizes="180x180" href="/apple-touch-icon.png"', home_html)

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
        self.assertIn('id="rail-add-commitment"', body)
        self.assertIn('aria-label="Add commitment"', body)
        self.assertIn('class="icon"', body)
        self.assertIn('Mark done', body)

        status, headers, detail = self.request('GET', '/item/budget-signoff')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('Approve Q2 budget', detail)
        self.assertIn('Audit history', detail)
        self.assertIn('created', detail)
        self.assertIn('deadline confirmed', detail)
        self.assertIn('Draft Q2 budget', detail)
        self.assertIn('js-edit-commitment', detail)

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
        self.assertIn(
            '<a href="https://example.com/path?a=1&amp;b=2" rel="noopener noreferrer" target="_blank">example</a>',
            note_body,
        )

        status, _, _ = self.request('GET', '/note/missing.md')
        self.assertEqual(status, 404)

    def test_markdown_v1_features_and_xss(self):
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / '2026-12-19-ai-plan.md').write_text('# AI plan\n', encoding='utf-8')
        (notes_dir / 'foo.md').write_text('# Foo\n', encoding='utf-8')

        md = (
            'Line one wraps\n'
            'onto line two.\n\n'
            'Hard break here  \n'
            'next line.\n\n'
            'Emphasis: ***bold italic***, **bold**, and *italic*.\n\n'
            '| Name | Link | Notes |\n'
            '| --- | :---: | ---: |\n'
            '| **Plan** | [AI Plan](../memory/private/2026-12-19-ai-plan.md) | `a|b` |\n'
            '| `XSS` | [bad](javascript:alert(1)) | <script>alert(2)</script> |\n\n'
            'Relative links: [Foo1](memory/private/foo.md), [Foo2](./foo.md), '
            '[Escape](../README.md), [Traversal](../memory/private/../README.md).\n\n'
            'File ref: [staff.py:84](/home/bryan/code/staff/staff.py:84).\n\n'
            'External: [Docs](https://example.com/docs).\n\n'
            'Unsafe: [j](javascript:alert(1)) [d](data:text/html,<b>x</b>) [v](vbscript:msgbox(1)).\n\n'
            '- Parent A\n'
            '  - Child A1\n'
            '    1. Step 1\n'
            '    2. Step 2\n'
            '  - Child A2\n'
            '- Parent B\n'
        )
        rendered = dashboard.render_markdown(md, root=self.root)

        # Paragraph wrapping vs trailing two-space hard break.
        self.assertIn('<p>Line one wraps onto line two.</p>', rendered)
        self.assertIn('<p>Hard break here<br>next line.</p>', rendered)

        # Emphasis parsing with no misnested tags.
        self.assertIn('<strong><em>bold italic</em></strong>, <strong>bold</strong>, and <em>italic</em>', rendered)
        self.assertNotIn('<strong>*bold italic</strong>*', rendered)

        # Markdown table with inline formatting and escaped XSS.
        self.assertIn('<div class="table-wrap"><table>', rendered)
        self.assertIn('<th class="align-center">Link</th>', rendered)
        self.assertIn('<th class="align-right">Notes</th>', rendered)
        self.assertIn('<td><strong>Plan</strong></td>', rendered)
        self.assertIn('<a href="/note/2026-12-19-ai-plan.md">AI Plan</a>', rendered)
        self.assertIn('<code>a|b</code>', rendered)
        self.assertNotIn('<script>alert(2)</script>', rendered)
        self.assertIn('&lt;script&gt;alert(2)&lt;/script&gt;', rendered)

        # Relative note links vs rejected traversal links.
        self.assertIn('<a href="/note/foo.md">Foo1</a>', rendered)
        self.assertIn('<a href="/note/foo.md">Foo2</a>', rendered)
        self.assertNotIn('/note/README.md', rendered)

        # Absolute local file reference.
        self.assertIn('<code class="file-ref">staff.py:84</code>', rendered)

        # External link target and rel.
        self.assertIn(
            '<a href="https://example.com/docs" rel="noopener noreferrer" target="_blank">Docs</a>',
            rendered,
        )

        # Unsafe schemes remain escaped plain text.
        self.assertNotIn('href="javascript:', rendered)
        self.assertNotIn('href="data:', rendered)
        self.assertNotIn('href="vbscript:', rendered)
        self.assertNotIn('<b>x</b>', rendered)

        # Nested lists.
        self.assertIn(
            '<ul><li>Parent A<ul><li>Child A1<ol><li>Step 1</li><li>Step 2</li></ol></li>'
            '<li>Child A2</li></ul></li><li>Parent B</li></ul>',
            rendered,
        )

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
            self.assertNotIn('<svg onload', body, route)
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

        # POST /api/note/ rejects traversal as well.
        for bad_note in ('..%2F..%2Foutside.md', 'sub%2Fnested.md', 'plain.txt'):
            status, headers, _ = self.post_json(f'/api/note/{bad_note}', {'content': 'pwned'})
            self.assertEqual(status, 400, bad_note)
            self.assertSecurityHeaders(headers)
        self.assertEqual((self.root / 'outside.md').read_text(encoding='utf-8'), 'outside secret')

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

        status, _, _ = self.post_json('/api/note/link.md', {'content': 'overwrite attempt'})
        self.assertEqual(status, 403)
        self.assertEqual(secret_file.read_text(encoding='utf-8'), 'TOP_SECRET_VALUE')

        # 2. Symlinked priorities.md (read and write both refused)
        (self.root / '.staff').mkdir()
        prio_link = self.root / '.staff/priorities.md'
        prio_link.symlink_to(secret_file)
        status, _, body = self.request('GET', '/')
        self.assertEqual(status, 403)
        self.assertNotIn('TOP_SECRET_VALUE', body)
        status, _, _ = self.post_json('/api/priorities', {'content': 'overwrite attempt'})
        self.assertEqual(status, 403)
        self.assertEqual(secret_file.read_text(encoding='utf-8'), 'TOP_SECRET_VALUE')
        prio_link.unlink()

        # 3. Symlinked staff.sqlite3 (read and write refused)
        ext_staff_db = outside_dir / 'ext_staff.sqlite3'
        create_staff_db(ext_staff_db)
        staff_link = self.root / '.staff/staff.sqlite3'
        staff_link.symlink_to(ext_staff_db)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/item/any')
        self.assertEqual(status, 403)
        status, _, _ = self.post_json(
            '/api/commitments/add',
            {'key': 'sym-test', 'action': 'x', 'owner': 'Bryan', 'source': 's'},
        )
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
        status, _, _ = self.post_json(
            '/api/commitments/add',
            {'key': 'wal-test', 'action': 'x', 'owner': 'Bryan', 'source': 's'},
        )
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
        status, _, _ = self.request('GET', '/api/chat/chief')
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

    def test_method_not_allowed_and_read_only_mode(self):
        for method in ('PUT', 'PATCH', 'DELETE', 'OPTIONS'):
            status, headers, _ = self.request(method, '/', body='x=1')
            self.assertEqual(status, 405, method)
            self.assertEqual(headers.get('allow'), 'GET, HEAD')
            self.assertSecurityHeaders(headers)

        # Non-writable endpoints reject POST even in writable mode.
        for path in ('/', '/api/health'):
            status, headers, _ = self.request('POST', path, body='{}')
            self.assertEqual(status, 405, path)
            self.assertEqual(headers.get('allow'), 'GET, HEAD')
            self.assertSecurityHeaders(headers)

        # --read-only server rejects ALL POST endpoints with 405 and hides write controls.
        ro_server = self._start_server(read_only=True)
        ro_port = ro_server.server_address[1]

        status, _, home = self.request('GET', '/', port=ro_port)
        self.assertEqual(status, 200)
        self.assertIn('Read-only', home)
        self.assertNotIn('id="rail-add-commitment"', home)
        self.assertNotIn('priorities-edit-btn', home)
        self.assertNotIn('meta name="csrf-token"', home)

        for path in (
            '/api/commitments/add',
            '/api/commitments/update',
            '/api/priorities',
            '/api/note/test.md',
            '/api/chat/chief',
        ):
            status, headers, _ = self.post_json(path, {'content': 'x'}, server=ro_server)
            self.assertEqual(status, 405, path)
            self.assertEqual(headers.get('allow'), 'GET, HEAD')
            self.assertSecurityHeaders(headers)

    def test_csrf_and_origin_protection(self):
        # Missing CSRF token -> 403
        status, headers, body = self.post_json('/api/priorities', {'content': 'hi'}, csrf=False)
        self.assertEqual(status, 403)
        self.assertSecurityHeaders(headers)
        self.assertIn('CSRF', body)

        # Wrong CSRF token -> 403
        status, _, _ = self.post_json('/api/priorities', {'content': 'hi'}, csrf='wrong-token')
        self.assertEqual(status, 403)

        # Cross-origin Origin header -> 403
        status, _, _ = self.post_json(
            '/api/priorities', {'content': 'hi'},
            extra_headers={'Origin': 'http://evil.example'},
        )
        self.assertEqual(status, 403)

        # Mismatched port in Origin -> 403
        status, _, _ = self.post_json(
            '/api/priorities', {'content': 'hi'},
            extra_headers={'Origin': f'http://127.0.0.1:{self.port + 1}'},
        )
        self.assertEqual(status, 403)

        # Cross-site Sec-Fetch-Site -> 403
        status, _, _ = self.post_json(
            '/api/priorities', {'content': 'hi'},
            extra_headers={'Sec-Fetch-Site': 'cross-site'},
        )
        self.assertEqual(status, 403)

        # Matching Origin + same-origin Sec-Fetch-Site + valid CSRF -> 200
        status, _, body = self.post_json(
            '/api/priorities', {'content': '# Allowed\n'},
            extra_headers={
                'Origin': f'http://127.0.0.1:{self.port}',
                'Sec-Fetch-Site': 'same-origin',
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['ok'])

        # Form-encoded body with csrf_token field -> 200
        form_body = urllib.parse.urlencode({
            'csrf_token': self.server.csrf_token,
            'key': 'form-item',
            'action': 'Submitted via form',
            'owner': 'Bryan',
            'status': 'open',
            'source': 'web-form',
        })
        status, _, body = self.request(
            'POST', '/api/commitments/add', body=form_body,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['item']['key'], 'form-item')

    def test_commitments_add_and_update_api(self):
        # Add valid commitment
        status, headers, body = self.post_json(
            '/api/commitments/add',
            {
                'key': 'launch-v1',
                'action': 'Review v1 dashboard',
                'owner': 'Bryan',
                'status': 'decision',
                'due': '2027-01-15',
                'review_on': '2027-01-10',
                'source': 'brief-1',
            },
        )
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        data = json.loads(body)
        self.assertEqual(data['item']['key'], 'launch-v1')
        self.assertEqual(data['item']['due'], '2027-01-15')
        self.assertEqual(data['item']['review_on'], '2027-01-10')

        # Restrictive permissions on .staff and staff.sqlite3
        self.assertEqual((self.root / '.staff').stat().st_mode & 0o077, 0)
        self.assertEqual((self.root / '.staff/staff.sqlite3').stat().st_mode & 0o077, 0)

        # Duplicate key -> 409
        status, _, _ = self.post_json(
            '/api/commitments/add',
            {'key': 'launch-v1', 'action': 'Dup', 'owner': 'Bryan', 'source': 's'},
        )
        self.assertEqual(status, 409)

        # Invalid inputs -> 400
        invalid_adds = [
            {'key': 'BAD KEY!', 'action': 'x', 'owner': 'Bryan', 'source': 's'},
            {'key': 'ok-key', 'action': '   ', 'owner': 'Bryan', 'source': 's'},
            {'key': 'ok-key', 'action': 'x', 'owner': 'Bryan', 'source': 's', 'status': 'done'},
            {'key': 'ok-key', 'action': 'x', 'owner': 'Bryan', 'source': 's', 'due': '2027-02-29'},
            {'key': 'ok-key', 'action': 'x', 'owner': 'Bryan', 'source': 's', 'review_on': '01/01/2027'},
        ]
        for bad in invalid_adds:
            status, _, _ = self.post_json('/api/commitments/add', bad)
            self.assertEqual(status, 400, bad)

        # Update unknown key -> 404
        status, _, _ = self.post_json(
            '/api/commitments/update',
            {'key': 'no-such-key', 'status': 'done'},
        )
        self.assertEqual(status, 404)

        # Partial update clears due, keeps review_on/action/owner/source, uses default reason
        status, _, body = self.post_json(
            '/api/commitments/update',
            {'key': 'launch-v1', 'due': 'clear', 'status': 'open'},
        )
        self.assertEqual(status, 200)
        updated = json.loads(body)['item']
        self.assertIsNone(updated['due'])
        self.assertEqual(updated['review_on'], '2027-01-10')
        self.assertEqual(updated['action'], 'Review v1 dashboard')
        self.assertEqual(updated['status'], 'open')

        # Quick mark done with explicit reason
        status, _, body = self.post_json(
            '/api/commitments/update',
            {'key': 'launch-v1', 'status': 'done', 'reason': 'Verified complete'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['item']['status'], 'done')

        # Verify append-only events audit trail in SQLite
        with closing(sqlite3.connect(self.root / '.staff/staff.sqlite3')) as db:
            rows = db.execute(
                'SELECT reason, snapshot FROM events WHERE key=? ORDER BY id ASC',
                ('launch-v1',),
            ).fetchall()
        self.assertEqual([r[0] for r in rows], ['created', 'Updated via dashboard', 'Verified complete'])
        self.assertEqual(json.loads(rows[-1][1])['status'], 'done')

    def test_atomic_priorities_and_note_save_api(self):
        # Priorities save creates .staff/priorities.md with 0o600 and no leftover temp files.
        md_content = '# Priorities\n\n- ***Ship*** v1\n- <script>alert(1)</script>\n'
        status, headers, body = self.post_json('/api/priorities', {'content': md_content})
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        data = json.loads(body)
        self.assertEqual(data['content'], md_content)
        self.assertIn('<strong><em>Ship</em></strong>', data['rendered_html'])
        self.assertNotIn('<script>alert(1)</script>', data['rendered_html'])

        prio_path = self.root / '.staff/priorities.md'
        self.assertEqual(prio_path.read_text(encoding='utf-8'), md_content)
        self.assertEqual(prio_path.stat().st_mode & 0o077, 0)
        self.assertEqual([p.name for p in (self.root / '.staff').iterdir() if p.name.startswith('.tmp-')], [])

        # Existing note atomic save
        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        note_path = notes_dir / 'plan.md'
        note_path.write_text('# Old\n', encoding='utf-8')

        new_note = '# Updated\n\n| Col |\n| --- |\n| Value |\n'
        status, headers, body = self.post_json('/api/note/plan.md', {'content': new_note})
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        ndata = json.loads(body)
        self.assertEqual(ndata['name'], 'plan.md')
        self.assertEqual(ndata['size'], len(new_note.encode('utf-8')))
        self.assertIn('<table>', ndata['rendered_html'])
        self.assertEqual(note_path.read_text(encoding='utf-8'), new_note)
        self.assertEqual(note_path.stat().st_mode & 0o077, 0)
        self.assertEqual([p.name for p in notes_dir.iterdir() if p.name.startswith('.tmp-')], [])

        # Missing note -> 404 (does not create arbitrary new files)
        status, _, _ = self.post_json('/api/note/nonexistent.md', {'content': 'nope'})
        self.assertEqual(status, 404)
        self.assertFalse((notes_dir / 'nonexistent.md').exists())

    def test_chat_api_get_and_post_with_mock_t3(self):
        dir_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(dir_path)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('chief', 'thr_chief_1', 'Chief of Staff', '2026-12-19T18:00:00+00:00'),
            )
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('research', None, 'Research Director', '2026-12-19T18:05:00+00:00'),
            )
            db.commit()

        def fake_t3(argv, cwd, prompt=None, timeout=20):
            if argv[0] == 'show':
                return {
                    'thread': {
                        'threadId': argv[1],
                        'title': 'Chief of Staff',
                        'status': 'completed',
                        'providerInstanceId': 'antigravity',
                        'model': 'gemini-4-neon',
                        'waitingForInput': False,
                    },
                    'messages': [
                        {
                            'role': 'user',
                            'text': 'Check [staff.py:84](/home/bryan/code/staff/staff.py:84)',
                            'runId': 'run_1',
                            'timestamp': '2026-12-19T20:00:00Z',
                        },
                        {
                            'role': 'assistant',
                            'text': 'Done! <script>alert("chat")</script>',
                            'runId': 'run_1',
                            'timestamp': '2026-12-19T20:01:00Z',
                        },
                    ],
                }
            if argv[0] == 'send':
                return {'threadId': argv[1], 'status': 'running', 'runId': 'run_2'}
            raise AssertionError(f'Unexpected argv: {argv}')

        self.t3_handler = fake_t3

        # GET /api/chat/chief?messages=999 clamps to 50 and renders escaped Markdown
        status, headers, body = self.request('GET', '/api/chat/chief?messages=999')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        data = json.loads(body)
        self.assertEqual(data['role'], 'chief')
        self.assertEqual(data['threadId'], 'thr_chief_1')
        self.assertEqual(data['providerInstanceId'], 'antigravity')
        self.assertEqual(data['model'], 'gemini-4-neon')
        self.assertEqual(self.t3_calls[-1]['argv'], ['show', 'thr_chief_1', '--messages', '50'])
        self.assertIn('<code class="file-ref">staff.py:84</code>', data['messages'][0]['rendered_html'])
        self.assertNotIn('<script>', data['messages'][1]['rendered_html'])
        self.assertIn('&lt;script&gt;', data['messages'][1]['rendered_html'])

        # POST /api/chat/chief uses bound thread ID (ignores client threadId) and passes NO --wait
        status, headers, body = self.post_json(
            '/api/chat/chief',
            {'message': 'Status update please', 'threadId': 'thr_evil_override'},
        )
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        send_data = json.loads(body)
        self.assertEqual(send_data['threadId'], 'thr_chief_1')
        self.assertEqual(self.t3_calls[-1]['argv'], ['send', 'thr_chief_1', '-'])
        self.assertNotIn('--wait', self.t3_calls[-1]['argv'])
        self.assertEqual(self.t3_calls[-1]['prompt'], 'Status update please')

        # Blank or oversized message -> 400
        status, _, _ = self.post_json('/api/chat/chief', {'message': '   '})
        self.assertEqual(status, 400)
        status, _, _ = self.post_json('/api/chat/chief', {'message': 'a' * 16001})
        self.assertEqual(status, 400)

        # Unbound or unknown role -> 404
        status, _, _ = self.request('GET', '/api/chat/research')
        self.assertEqual(status, 404)
        status, _, _ = self.request('GET', '/api/chat/nonexistent')
        self.assertEqual(status, 404)
        status, _, _ = self.post_json('/api/chat/nonexistent', {'message': 'hi'})
        self.assertEqual(status, 404)

        # T3 unavailable -> 503 JSON
        def broken_t3(argv, cwd, prompt=None, timeout=20):
            raise dashboard.T3UnavailableError('T3 daemon not reachable')

        self.t3_handler = broken_t3
        status, headers, body = self.request('GET', '/api/chat/chief')
        self.assertEqual(status, 503)
        self.assertSecurityHeaders(headers)
        self.assertIn('not reachable', json.loads(body)['error'])

        status, _, body = self.post_json('/api/chat/chief', {'message': 'hello'})
        self.assertEqual(status, 503)
        self.assertIn('not reachable', json.loads(body)['error'])

        # Thread ID starting with '-' is rejected before reaching T3 CLI (flag injection guard)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('evil', '--help', 'Evil', '2026-12-19T18:06:00+00:00'),
            )
            db.commit()
        calls_before = len(self.t3_calls)
        status, _, _ = self.request('GET', '/api/chat/evil')
        self.assertEqual(status, 403)
        status, _, _ = self.post_json('/api/chat/evil', {'message': 'hi'})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.t3_calls), calls_before)

    def test_origin_edge_cases_emphasis_and_404_update_no_side_effect(self):
        # 404 update on fresh workspace must not create .staff/ or staff.sqlite3
        status, _, _ = self.post_json(
            '/api/commitments/update', {'key': 'missing-key', 'status': 'done'}
        )
        self.assertEqual(status, 404)
        self.assertFalse((self.root / '.staff').exists())

        # Mixed emphasis delimiters never emit misnested tags
        mixed1 = dashboard.render_markdown('***a** b*')
        self.assertNotIn('<strong><em>a</strong>', mixed1)
        mixed2 = dashboard.render_markdown('**a *b** c*')
        self.assertNotIn('<em>b</strong>', mixed2)
        nested = dashboard.render_markdown('**bold *italic* bold**')
        self.assertIn('<strong>bold <em>italic</em> bold</strong>', nested)

        # Strict Origin / Sec-Fetch-Site edge cases all return 403 without dropping connection
        bad_header_sets = [
            {'Origin': f'http://127.0.0.1:abc'},
            {'Origin': f'http://127.0.0.1:99999'},
            {'Origin': f'https://127.0.0.1:{self.port}'},
            {'Origin': ''},
            {'Origin': '   '},
            {'Origin': f'http://evil@127.0.0.1:{self.port}/evil'},
            {'Origin': 'http://127.0.0.1:0'},
            {'Sec-Fetch-Site': ''},
            {'Sec-Fetch-Site': '   '},
        ]
        for extra in bad_header_sets:
            status, headers, _ = self.post_json(
                '/api/priorities', {'content': 'blocked'}, extra_headers=extra
            )
            self.assertEqual(status, 403, f'Expected 403 for {extra}, got {status}')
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

    def test_needs_bryan_vs_waiting_external_grouping_and_live_json_apis(self):
        self.assertTrue(dashboard.is_bryan_owner('Bryan'))
        self.assertTrue(dashboard.is_bryan_owner('  me  '))
        self.assertTrue(dashboard.is_bryan_owner('Bryan Smith'))
        self.assertFalse(dashboard.is_bryan_owner('Bryanna'))
        self.assertFalse(dashboard.is_bryan_owner('Alex'))

        today = datetime.now(TZ).date()
        yesterday = (today - timedelta(days=1)).isoformat()
        next_week = (today + timedelta(days=7)).isoformat()

        db_path = self.root / '.staff/staff.sqlite3'
        create_staff_db(db_path)
        with closing(sqlite3.connect(db_path)) as db:
            db.executemany(
                'INSERT INTO items VALUES (?,?,?,?,?,?,?,?)',
                [
                    ('dec-ext', 'Approve contract', 'Legal', 'decision', yesterday, None, 'mail-1', '2026-12-19T12:00:00Z'),
                    ('open-me', 'Draft roadmap', 'me', 'open', None, today.isoformat(), 'note-1', '2026-12-19T13:00:00Z'),
                    ('wait-bryan', 'Reply to partner', 'Bryan Smith', 'waiting', next_week, None, 'mail-2', '2026-12-19T14:00:00Z'),
                    ('wait-ext', 'Await vendor quote', 'Jordan', 'waiting', next_week, None, 'mail-3', '2026-12-19T15:00:00Z'),
                    ('open-ext', 'Build landing page', 'Alex', 'open', None, next_week, 'doc-1', '2026-12-19T16:00:00Z'),
                    ('done-item', 'Ship v1', 'Bryan', 'done', yesterday, None, 'doc-2', '2026-12-18T10:00:00Z'),
                ],
            )
            db.execute(
                'INSERT INTO events (key, reason, snapshot) VALUES (?,?,?)',
                ('dec-ext', 'created', json.dumps({'status': 'decision', 'owner': 'Legal'})),
            )
            db.commit()

        dir_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(dir_path)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO assignments VALUES (?,?,?,?,?,?,?,?,?,?)',
                ('tkt-1', 'engineering', 'thr_1', 'tok_1', 'Run audit', 'returned', 'r1',
                 'Audit **passed**.', '2026-12-19T18:00:00Z', '2026-12-19T18:05:00Z'),
            )
            db.commit()

        notes_dir = self.root / 'memory/private'
        notes_dir.mkdir(parents=True)
        (notes_dir / 'brief.md').write_text('# Brief\n\nHello.\n', encoding='utf-8')

        status, headers, body = self.request('GET', '/api/commitments')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        data = json.loads(body)
        self.assertEqual([i['key'] for i in data['needs_bryan']], ['dec-ext', 'open-me', 'wait-bryan'])
        self.assertEqual([i['key'] for i in data['waiting_external']], ['open-ext', 'wait-ext'])
        self.assertTrue(data['waiting_external'][0]['delegated'])
        self.assertFalse(data['waiting_external'][1]['delegated'])
        self.assertEqual([i['key'] for i in data['closed']], ['done-item'])
        self.assertEqual(data['counts']['needs_bryan'], 3)
        self.assertEqual(data['counts']['waiting_external'], 2)
        self.assertEqual(data['counts']['closed'], 1)
        self.assertEqual(data['counts']['overdue_or_today'], 2)

        # Home page cockpit renders Needs Your Input, Waiting on Others, Delegated, Ask Chief
        status, _, home = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('Needs Your Input', home)
        self.assertIn('Waiting on Others', home)
        self.assertIn('Delegated', home)
        self.assertIn('Ask Chief', home)

        # Live detail JSON endpoints: /api/item/<key>, /api/job/<ticket>, /api/note/<name>
        status, _, body = self.request('GET', '/api/item/dec-ext')
        self.assertEqual(status, 200)
        item_data = json.loads(body)
        self.assertEqual(item_data['item']['key'], 'dec-ext')
        self.assertEqual(len(item_data['events']), 1)

        status, _, body = self.request('GET', '/api/job/tkt-1')
        self.assertEqual(status, 200)
        job_data = json.loads(body)
        self.assertEqual(job_data['job']['ticket'], 'tkt-1')
        self.assertIn('<strong>passed</strong>', job_data['reply_html'])

        status, _, body = self.request('GET', '/api/note/brief.md')
        self.assertEqual(status, 200)
        note_data = json.loads(body)
        self.assertEqual(note_data['name'], 'brief.md')
        self.assertIn('<h1>Brief</h1>', note_data['rendered_html'])

    def test_file_viewer_and_api_file_security_and_previews(self):
        # Verify web assets are loaded from web/ and exposed on module attributes.
        self.assertTrue(dashboard.STYLESHEET)
        self.assertTrue(dashboard.APP_JS)
        self.assertIn('cockpit-shell', dashboard.STYLESHEET)

        # Verify repeatable --allow-dir CLI argument parsing.
        parsed = dashboard.parse_args(['--allow-dir', '/tmp/a', '--allow-dir', '/tmp/b', '--read-only'])
        self.assertEqual(parsed.allow_dir, ['/tmp/a', '/tmp/b'])
        self.assertTrue(parsed.read_only)

        docs = self.root / 'docs'
        docs.mkdir()
        pdf_path = docs / 'brief.pdf'
        pdf_path.write_bytes(b'%PDF-1.4\n%synthetic\n')
        svg_path = docs / 'diagram.svg'
        svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding='utf-8')
        md_path = docs / 'report.md'
        md_path.write_text('# Report\n\n<script>alert("md")</script>\n', encoding='utf-8')
        csv_path = docs / 'metrics.csv'
        csv_lines = ['col_a,col_b'] + [f'row{i},{i * 10}' for i in range(250)]
        csv_path.write_text('\n'.join(csv_lines) + '\n', encoding='utf-8')
        py_path = docs / 'script.py'
        py_path.write_text('print("hello")\n', encoding='utf-8')

        # Sensitive / forbidden files inside allow_dir
        (self.root / '.env').write_text('SECRET=1', encoding='utf-8')
        (self.root / '.git').mkdir()
        (self.root / '.git/config.txt').write_text('git', encoding='utf-8')
        (docs / 'api_secret.txt').write_text('shh', encoding='utf-8')
        (docs / 'auth_token.json').write_text('{}', encoding='utf-8')
        (docs / 'creds_credential.txt').write_text('pw', encoding='utf-8')
        (docs / 'private.key').write_text('key', encoding='utf-8')
        (docs / 'app.sqlite3').write_bytes(b'sqlite')
        (docs / 'bad.html').write_text('<script>x</script>', encoding='utf-8')

        outside_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(outside_tmp.cleanup)
        outside_file = Path(outside_tmp.name) / 'outside.txt'
        outside_file.write_text('outside data', encoding='utf-8')
        escaping_symlink = docs / 'escape.txt'
        escaping_symlink.symlink_to(outside_file)

        # 1. PDF raw serving + API preview
        q_pdf = urllib.parse.quote(str(pdf_path), safe='')
        status, headers, body = self.request('GET', f'/file?path={q_pdf}')
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('content-type'), 'application/pdf')
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertIn('inline', headers.get('content-disposition', ''))
        self.assertTrue(body.startswith('%PDF-1.4'))

        status, headers, body = self.request('GET', f'/api/file?path={q_pdf}')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertEqual(json.loads(body)['kind'], 'pdf')

        # 2. SVG raw serving includes sandbox CSP
        q_svg = urllib.parse.quote(str(svg_path), safe='')
        status, headers, _ = self.request('GET', f'/file?path={q_svg}')
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('content-type'), 'image/svg+xml')
        self.assertIn("default-src 'none'", headers.get('content-security-policy', ''))
        self.assertIn('sandbox', headers.get('content-security-policy', ''))

        # 3. Markdown preview escapes XSS
        q_md = urllib.parse.quote(str(md_path), safe='')
        status, _, body = self.request('GET', f'/api/file?path={q_md}')
        self.assertEqual(status, 200)
        md_data = json.loads(body)
        self.assertEqual(md_data['kind'], 'markdown')
        self.assertNotIn('<script>alert("md")</script>', md_data['rendered_html'])
        self.assertIn('&lt;script&gt;', md_data['rendered_html'])

        # 4. CSV preview caps at 200 rows + reports total_rows
        q_csv = urllib.parse.quote(str(csv_path), safe='')
        status, _, body = self.request('GET', f'/api/file?path={q_csv}')
        self.assertEqual(status, 200)
        csv_data = json.loads(body)
        self.assertEqual(csv_data['kind'], 'csv')
        self.assertEqual(csv_data['headers'], ['col_a', 'col_b'])
        self.assertEqual(len(csv_data['rows']), 200)
        self.assertEqual(csv_data['total_rows'], 250)
        self.assertTrue(csv_data['truncated'])

        # 5. Text / Python preview
        q_py = urllib.parse.quote(str(py_path), safe='')
        status, _, body = self.request('GET', f'/api/file?path={q_py}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['kind'], 'text')

        # 6. Forbidden paths return 403 on both /file and /api/file
        forbidden = [
            outside_file,
            escaping_symlink,
            self.root / '.env',
            self.root / '.git/config.txt',
            docs / 'api_secret.txt',
            docs / 'auth_token.json',
            docs / 'creds_credential.txt',
            docs / 'private.key',
            docs / 'app.sqlite3',
            docs / 'bad.html',
        ]
        for bad_path in forbidden:
            qp = urllib.parse.quote(str(bad_path), safe='')
            st1, _, b1 = self.request('GET', f'/file?path={qp}')
            st2, _, b2 = self.request('GET', f'/api/file?path={qp}')
            self.assertEqual(st1, 403, f'/file should reject {bad_path}')
            self.assertEqual(st2, 403, f'/api/file should reject {bad_path}')
            self.assertNotIn('outside data', b1)
            self.assertNotIn('outside data', b2)

        # Missing allowed-extension file inside allow_dir -> 404
        q_missing = urllib.parse.quote(str(docs / 'nope.txt'), safe='')
        status, _, _ = self.request('GET', f'/api/file?path={q_missing}')
        self.assertEqual(status, 404)

        # 7. Markdown clickable file links ONLY for allowlisted valid files
        md_links = (
            f'Allowed: [script.py:1]({py_path}:1) and [Brief]({pdf_path}). '
            f'Blocked: [Secret]({docs / "api_secret.txt"}) and [Outside]({outside_file}).'
        )
        html_out = dashboard.render_markdown(md_links, root=self.root, allow_dirs=[self.root])
        self.assertIn('class="file-link"', html_out)
        self.assertIn(f'data-preview-path="{py_path.resolve()}"', html_out)
        self.assertIn('data-preview-label="script.py:1"', html_out)
        self.assertIn('<code class="file-ref">Secret</code>', html_out)
        self.assertIn('<code class="file-ref">Outside</code>', html_out)

    def test_calendar_get_and_post_sync(self):
        # Missing cache returns graceful empty state and creates no files.
        status, headers, body = self.request('GET', '/api/calendar')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        empty = json.loads(body)
        self.assertFalse(empty['present'])
        self.assertEqual(empty['events'], [])
        self.assertFalse((self.root / '.staff').exists())

        # CSRF & Origin enforced on POST /api/calendar/sync
        status, _, _ = self.post_json('/api/calendar/sync', {}, csrf=False)
        self.assertEqual(status, 403)
        status, _, _ = self.post_json(
            '/api/calendar/sync', {}, extra_headers={'Origin': 'http://evil.example'}
        )
        self.assertEqual(status, 403)

        # Read-only mode rejects POST /api/calendar/sync with 405
        ro_server = self._start_server(read_only=True)
        status, headers, _ = self.post_json('/api/calendar/sync', {}, server=ro_server)
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('allow'), 'GET, HEAD')

        # Pre-create a meeting note linked to evt-100 to verify attachment
        meetings_dir = self.root / 'memory/private/meetings'
        meetings_dir.mkdir(parents=True)
        (meetings_dir / '2026-12-20-sync.md').write_text(
            '---\nevent_id: "evt-100"\ntitle: "Weekly Sync"\n---\n\n## Notes\n',
            encoding='utf-8',
        )

        # Successful sync with mock runner writes 0o600 cache atomically
        def fake_sync(root, window_days=10):
            return {
                'synced_at': '2026-12-19T22:00:00-05:00',
                'window_days': window_days,
                'events': [
                    {
                        'event_id': 'evt-100',
                        'calendar_id': 'primary',
                        'title': 'Weekly Sync',
                        'start': '2026-12-20T09:00:00-05:00',
                        'end': '2026-12-20T09:30:00-05:00',
                        'location': 'Zoom',
                        'video_url': 'https://us02web.zoom.us/j/123456789',
                        'attendees': ['Bryan', 'Alex'],
                    },
                    {
                        'event_id': 'evt-200',
                        'calendar_id': 'primary',
                        'title': 'Dinner at Zingerman\'s Roadhouse',
                        'start': '2026-12-21T19:00:00-05:00',
                        'end': '2026-12-21T20:30:00-05:00',
                        'description': 'OpenTable reservation confirmed. Confirmation # OT88921.',
                        'attendees': ['Bryan'],
                    },
                    {
                        'event_id': 'evt-cruft-1',
                        'calendar_id': 'primary',
                        'title': 'Charlie Korner\'s Birthday',
                        'start': '2026-12-22',
                        'end': '2026-12-23',
                    },
                    {
                        'event_id': 'evt-cruft-2',
                        'calendar_id': 'primary',
                        'title': 'Tick/heartworm meds',
                        'start': '2026-12-23',
                        'end': '2026-12-24',
                    },
                ],
            }

        self.calendar_handler = fake_sync
        status, headers, body = self.post_json('/api/calendar/sync', {})
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        cal = json.loads(body)
        self.assertTrue(cal['present'])
        self.assertTrue(cal['require_meeting_or_reservation'])
        self.assertEqual([ev['event_id'] for ev in cal['events']], ['evt-100', 'evt-200'])
        self.assertEqual(cal['filtered_count'], 2)
        self.assertEqual(cal['events'][0]['note_name'], '2026-12-20-sync.md')
        self.assertIsNone(cal['events'][1]['note_name'])
        self.assertEqual(cal['events'][1]['reservation_info'], 'Conf. OT88921')
        self.assertEqual(len(cal['days']), 2)

        # Dismissing a calendar event persists in .staff/calendar_filters.json and hides it
        status, _, _ = self.post_json('/api/calendar/dismiss', {'event_id': 'evt-200'}, csrf=False)
        self.assertEqual(status, 403)
        status, _, _ = self.post_json('/api/calendar/dismiss', {'event_id': 'evt-200'}, server=ro_server)
        self.assertEqual(status, 405)
        status, _, body = self.post_json('/api/calendar/dismiss', {
            'event_id': 'evt-200',
            'title': 'Dinner at Zingerman\'s Roadhouse',
            'start': '2026-12-21T19:00:00-05:00',
        })
        self.assertEqual(status, 200)
        after_dismiss = json.loads(body)
        self.assertEqual([ev['event_id'] for ev in after_dismiss['events']], ['evt-100'])
        self.assertEqual(after_dismiss['dismissed_count'], 1)
        self.assertEqual(after_dismiss['dismissed_key'], 'id:evt-200')

        # Home HTML includes dismiss icon button and restore button when dismissed items exist
        _, _, dismiss_html = self.request('GET', '/')
        self.assertIn('js-dismiss-calendar-event', dismiss_html)
        self.assertIn('js-restore-calendar-events', dismiss_html)
        self.assertNotIn('Dinner at Zingerman', dismiss_html)

        # Restoring brings the event back
        status, _, body = self.post_json('/api/calendar/restore', {'dismiss_key': 'id:evt-200'})
        self.assertEqual(status, 200)
        after_restore = json.loads(body)
        self.assertEqual([ev['event_id'] for ev in after_restore['events']], ['evt-100', 'evt-200'])
        self.assertEqual(after_restore['dismissed_count'], 0)

        cache_file = self.root / '.staff/calendar_cache.json'
        self.assertTrue(cache_file.is_file())
        self.assertEqual(cache_file.stat().st_mode & 0o077, 0)

        # Private calendar_filters.json filters recurring IDs, titles, regexes, and 0-min solo tasks
        cache_file.write_text(
            json.dumps({
                'synced_at': '2026-12-20T09:00:00-05:00',
                'events': [
                    {
                        'id': 'work-1',
                        'summary': 'Project Sync',
                        'start': '2026-12-22T12:00:00-05:00',
                        'end': '2026-12-22T12:30:00-05:00',
                        'location': 'Microsoft Teams Meeting',
                        'htmlLink': 'https://calendar.google.com/event?eid=work1',
                        'conferenceData': {
                            'conferenceSolution': {'name': 'Microsoft Teams Meeting'},
                            'entryPoints': [{
                                'entryPointType': 'video',
                                'uri': 'https://teams.microsoft.com/meet/123456?p=abc',
                                'meetingCode': '123 456',
                                'passcode': 'Pass99',
                            }],
                        },
                        'attendees': ['Alex'],
                    },
                    {
                        'id': 'work-2',
                        'summary': 'Founder Sync',
                        'start': '2026-12-25T12:00:00-05:00',
                        'end': '2026-12-25T12:30:00-05:00',
                        'hangoutLink': 'https://meet.google.com/abc-defg-hij',
                        'conferenceData': {
                            'entryPoints': [
                                {'entryPointType': 'phone', 'label': '+1 555-010-2000', 'pin': '987654'},
                            ],
                        },
                        'attendees': ['Jason'],
                    },
                    {
                        'id': 'work-3',
                        'summary': 'Desc Zoom Call',
                        'start': '2026-12-26T10:00:00-05:00',
                        'end': '2026-12-26T10:30:00-05:00',
                        'video_url': 'javascript:alert(1)',
                        'description': 'Join here: https://us02web.zoom.us/j/99887766\nPasscode: Z123',
                        'attendees': ['Sam'],
                    },
                    {'id': 'spouse_series_20261222T201500Z', 'summary': 'Staff meeting', 'start': '2026-12-22T15:15:00-05:00', 'end': '2026-12-22T16:50:00-05:00'},
                    {'id': 'chore-1', 'summary': 'Take garbage out', 'start': '2026-12-24T17:00:00-05:00', 'end': '2026-12-24T17:00:00-05:00'},
                    {'id': 'task-0', 'summary': 'Pay water bill', 'start': '2026-12-24T18:00:00-05:00', 'end': '2026-12-24T18:00:00-05:00'},
                ],
            }),
            encoding='utf-8',
        )
        filters_file = self.root / '.staff/calendar_filters.json'
        filters_file.write_text(
            json.dumps({
                'exclude_event_id_prefixes': ['spouse_series'],
                'exclude_exact_titles': ['Staff meeting'],
                'exclude_title_regex': ['^take\\s+garbage\\s+out\\b'],
                'exclude_zero_duration_solo': True,
            }),
            encoding='utf-8',
        )
        status, _, body = self.request('GET', '/api/calendar')
        self.assertEqual(status, 200)
        filtered_cal = json.loads(body)
        self.assertEqual([e['title'] for e in filtered_cal['events']], ['Project Sync', 'Founder Sync', 'Desc Zoom Call'])
        self.assertEqual(filtered_cal['filtered_count'], 3)
        ev1, ev2, ev3 = filtered_cal['events']
        self.assertEqual(ev1['video_url'], 'https://teams.microsoft.com/meet/123456?p=abc')
        self.assertEqual(ev1['video_label'], 'Join Teams')
        self.assertEqual(ev1['meeting_code'], '123 456')
        self.assertEqual(ev1['passcode'], 'Pass99')
        self.assertEqual(ev1['html_link'], 'https://calendar.google.com/event?eid=work1')
        self.assertEqual(ev2['video_url'], 'https://meet.google.com/abc-defg-hij')
        self.assertEqual(ev2['video_label'], 'Join Meet')
        self.assertEqual(ev2['dial_in'], '+1 555-010-2000 (PIN 987654)')
        self.assertEqual(ev3['video_url'], 'https://us02web.zoom.us/j/99887766')
        self.assertEqual(ev3['video_label'], 'Join Zoom')
        self.assertEqual(ev3['passcode'], 'Z123')

        # Home page renders separated Calendar and Notes tabs, Join buttons, mobile Chat tab, and alert banner
        _, _, home_html = self.request('GET', '/')
        self.assertIn('data-view="calendar"', home_html)
        self.assertIn('data-view="notes"', home_html)
        self.assertIn('data-view="chat"', home_html)
        self.assertIn('id="mobile-chat-toggle"', home_html)
        self.assertIn('id="mobile-chat-fab"', home_html)
        self.assertIn('id="mobile-chat-badge"', home_html)
        self.assertIn('js-summary-card', home_html)
        self.assertIn('data-target-filter="needs_bryan"', home_html)
        self.assertIn('data-target-filter="urgent"', home_html)
        self.assertNotIn('data-view="calendar-notes"', home_html)
        self.assertIn('Join Teams', home_html)
        self.assertIn('Join Meet', home_html)
        self.assertIn('meeting-alert-banner', home_html)
        self.assertNotIn('javascript:alert(1)', home_html)
        self.assertIn('@media (max-width: 959px)', dashboard.STYLESHEET)
        self.assertIn('@media (max-width: 640px)', dashboard.STYLESHEET)

        # Symlinked calendar_filters.json is refused with 403
        outside_f = tempfile.TemporaryDirectory()
        self.addCleanup(outside_f.cleanup)
        ext_f = Path(outside_f.name) / 'f.json'
        ext_f.write_text('{}', encoding='utf-8')
        filters_file.unlink()
        filters_file.symlink_to(ext_f)
        status, _, _ = self.request('GET', '/api/calendar')
        self.assertEqual(status, 403)
        filters_file.unlink()

        # Sync error returns 503
        def fail_sync(root, window_days=10):
            raise dashboard.CalendarSyncError('Executor unreachable')

        self.calendar_handler = fail_sync
        status, _, body = self.post_json('/api/calendar/sync', {})
        self.assertEqual(status, 503)
        self.assertIn('unreachable', json.loads(body)['error'])

        # Symlinked calendar_cache.json is refused with 403
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        ext = Path(outside.name) / 'cal.json'
        ext.write_text('{"events": []}', encoding='utf-8')
        cache_file.unlink()
        cache_file.symlink_to(ext)
        status, _, _ = self.request('GET', '/api/calendar')
        self.assertEqual(status, 403)
        status, _, _ = self.request('GET', '/')
        self.assertEqual(status, 403)

    def test_meeting_notes_crud_and_security(self):
        # GET /api/meetings on empty workspace creates no directories.
        status, headers, body = self.request('GET', '/api/meetings')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertFalse(json.loads(body)['dir_present'])
        self.assertFalse((self.root / 'memory').exists())

        # Create meeting note from calendar event
        status, headers, body = self.post_json(
            '/api/meetings/save',
            {
                'event_id': 'evt-99',
                'calendar_id': 'primary',
                'title': 'Q1 Architecture Review!',
                'start': '2026-12-20T14:30:00-05:00',
                'attendees': ['Bryan', 'Jordan'],
            },
        )
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        created = json.loads(body)
        self.assertTrue(created['created'])
        self.assertEqual(created['name'], '2026-12-20-q1-architecture-review.md')
        self.assertIn('event_id: "evt-99"', created['content'])
        self.assertEqual(created['body'], '')
        self.assertNotIn('## Notes', created['content'])

        meetings_dir = self.root / 'memory/private/meetings'
        self.assertEqual(meetings_dir.stat().st_mode & 0o077, 0)
        note_path = meetings_dir / created['name']
        self.assertEqual(note_path.stat().st_mode & 0o077, 0)

        # Re-requesting with same event_id returns existing note without creating a duplicate
        status, _, body = self.post_json(
            '/api/meetings/save',
            {'event_id': 'evt-99', 'title': 'Q1 Architecture Review!', 'start': '2026-12-20T14:30:00-05:00'},
        )
        self.assertEqual(status, 200)
        reopened = json.loads(body)
        self.assertFalse(reopened['created'])
        self.assertEqual(reopened['name'], created['name'])

        # Name collision for a different event appends -HHMM
        status, _, body = self.post_json(
            '/api/meetings/save',
            {
                'event_id': 'evt-100',
                'title': 'Q1 Architecture Review!',
                'start': '2026-12-20T16:15:00-05:00',
            },
        )
        self.assertEqual(status, 200)
        collided = json.loads(body)
        self.assertTrue(collided['created'])
        self.assertEqual(collided['name'], '2026-12-20-q1-architecture-review-1615.md')

        # Free-form body update preserves YAML frontmatter (event_id link stays intact)
        status, _, body = self.post_json(
            '/api/meetings/save', {'name': created['name'], 'body': 'Free-form thoughts.\n\n- Decided to ship v2.\n'}
        )
        self.assertEqual(status, 200)
        saved = json.loads(body)
        self.assertIn('Decided to ship v2.', saved['rendered_html'])
        self.assertEqual(saved['frontmatter']['event_id'], 'evt-99')
        self.assertEqual(saved['body'], 'Free-form thoughts.\n\n- Decided to ship v2.\n')

        status, _, body = self.request('GET', f'/api/meetings/{created["name"]}')
        self.assertEqual(status, 200)
        self.assertIn('Decided to ship v2.', json.loads(body)['body'])

        status, _, body = self.request('GET', '/api/meetings')
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)['meetings']), 2)

        # Markdown file:/// and /abs/path links (.css, .js, #L lines) render as clickable preview links
        web_dir = self.root / 'web'
        web_dir.mkdir(exist_ok=True)
        css_f = web_dir / 'style.css'
        js_f = web_dir / 'app.js'
        css_f.write_text('body { color: #111; }\n', encoding='utf-8')
        js_f.write_text('console.log(1);\n', encoding='utf-8')
        md_links = (
            f'Updated [style.css](file://{css_f}) and '
            f'[app.js]({js_f}#L1-L5) and [bad.html](file://{self.root}/bad.html).'
        )
        rendered_links = dashboard.render_markdown(md_links, root=self.root, allow_dirs=[self.root])
        self.assertIn('class="file-link"', rendered_links)
        self.assertIn(f'data-preview-path="{css_f.resolve()}"', rendered_links)
        self.assertIn(f'data-preview-path="{js_f.resolve()}"', rendered_links)
        self.assertNotIn('(file://', rendered_links)
        self.assertIn('<code class="file-ref">bad.html</code>', rendered_links)
        extracted = dashboard.extract_output_files(md_links, [self.root])
        self.assertEqual([f['label'] for f in extracted], ['style.css', 'app.js'])

        # Chat image upload, serving, attachment sending, and security checks
        import base64
        dir_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(dir_path)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('chief', 'thr_img', 'Chief of Staff', '2026-12-19T18:00:00+00:00'),
            )
            db.commit()

        png_b64 = 'data:image/png;base64,' + base64.b64encode(dashboard.FAVICON_PNG).decode('ascii')
        status, headers, body = self.post_json(
            '/api/upload', {'filename': 'Screenshot 1.png', 'data_base64': png_b64}
        )
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        up = json.loads(body)
        self.assertTrue(up['ok'])
        self.assertEqual(up['mime'], 'image/png')
        self.assertTrue(up['url'].startswith('/api/upload/'))
        up_file = self.root / '.staff/uploads' / up['name']
        self.assertTrue(up_file.is_file())
        self.assertEqual(up_file.stat().st_mode & 0o077, 0)

        # GET /api/upload/<name> returns raw PNG bytes
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request('GET', up['url'])
            resp = conn.getresponse()
            raw_img = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader('Content-Type'), 'image/png')
            self.assertEqual(raw_img, dashboard.FAVICON_PNG)
        finally:
            conn.close()

        # Non-image payload rejected with 400; traversal rejected with 400; symlink refused with 403
        bad_b64 = base64.b64encode(b'not a real image at all').decode('ascii')
        status, _, _ = self.post_json('/api/upload', {'filename': 'fake.png', 'data_base64': bad_b64})
        self.assertEqual(status, 400)
        status, _, _ = self.request('GET', '/api/upload/..%2Fsecret.png')
        self.assertEqual(status, 400)

        # Sending image-only chat message appends attachment line and fetch_chat_thread parses thumbnail
        sent_prompts = []
        def mock_t3_img(argv, cwd, prompt=None, timeout=20):
            if argv[0] == 'send':
                sent_prompts.append(prompt)
                return {'status': 'running'}
            return {
                'thread': {'threadId': 'thr_img', 'title': 'Chief', 'status': 'idle'},
                'messages': [
                    {'role': 'user', 'text': sent_prompts[-1], 'timestamp': '2026-12-19T23:10:00-05:00'},
                ],
            }

        self.t3_handler = mock_t3_img
        status, _, body = self.post_json(
            '/api/chat/chief',
            {'message': '', 'attachments': [{'name': up['name'], 'original_name': 'Screenshot 1.png'}]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(sent_prompts), 1)
        self.assertIn('[Attached image "Screenshot 1.png" is saved at:', sent_prompts[0])

        status, _, body = self.request('GET', '/api/chat/chief')
        self.assertEqual(status, 200)
        chat_data = json.loads(body)
        msg0 = chat_data['messages'][0]
        self.assertEqual(len(msg0['attachments']), 1)
        self.assertTrue(msg0['attachments'][0]['is_image'])
        self.assertEqual(msg0['attachments'][0]['url'], up['url'])
        self.assertEqual(msg0['rendered_html'], '')

        outside_img_dir = tempfile.TemporaryDirectory()
        self.addCleanup(outside_img_dir.cleanup)
        ext_img = Path(outside_img_dir.name) / 'ext.png'
        ext_img.write_bytes(dashboard.FAVICON_PNG)
        (self.root / '.staff/uploads/sym.png').symlink_to(ext_img)
        status, _, _ = self.request('GET', '/api/upload/sym.png')
        self.assertEqual(status, 403)

        # Markdown preview endpoint
        status, _, body = self.post_json('/api/markdown/preview', {'content': '**Preview** <script>x</script>'})
        self.assertEqual(status, 200)
        prev = json.loads(body)['rendered_html']
        self.assertIn('<strong>Preview</strong>', prev)
        self.assertNotIn('<script>x</script>', prev)

        # Traversal, dotfile, CSRF, symlink, and --read-only checks
        for bad_name in ('../evil.md', 'sub/evil.md', 'bad.txt', '.md', '.hidden.md', '..evil.md'):
            status, _, _ = self.post_json('/api/meetings/save', {'name': bad_name, 'content': 'x'})
            self.assertEqual(status, 400, bad_name)
        status, _, _ = self.request('GET', '/api/meetings/..%2Fevil.md')
        self.assertEqual(status, 400)

        # YAML frontmatter round-trip with quotes and newline sanitization
        tpl = dashboard.build_meeting_template({
            'event_id': 'evt-"1"',
            'title': 'Sync "Q1"\n# Injected\u2028Heading',
            'attendees': ['Bob "The Boss"'],
            'date': '2026-12-20',
            'start': '2026-12-20T10:00:00-05:00',
        })
        self.assertNotIn('\n# Injected', tpl)
        meta, _body = dashboard.parse_frontmatter(tpl)
        self.assertEqual(meta['event_id'], 'evt-"1"')
        self.assertEqual(meta['attendees'], ['Bob "The Boss"'])
        self.assertEqual(meta['title'], 'Sync "Q1" # Injected Heading')

        # PDF /file CSP allows Chromium built-in PDF viewer and backslashes return 400
        pdf_path = self.root / 'brief.pdf'
        pdf_path.write_bytes(b'%PDF-1.4\n%%EOF\n')
        q_pdf = urllib.parse.quote(str(pdf_path), safe='')
        status, headers, _ = self.request('GET', f'/file?path={q_pdf}')
        self.assertEqual(status, 200)
        self.assertIn("object-src 'self'", headers.get('content-security-policy', ''))
        self.assertIn("frame-ancestors 'self'", headers.get('content-security-policy', ''))
        self.assertEqual(headers.get('x-frame-options'), 'SAMEORIGIN')

        q_bs = urllib.parse.quote(str(self.root) + '\\..\\brief.pdf', safe='')
        status, _, _ = self.request('GET', f'/file?path={q_bs}')
        self.assertEqual(status, 400)

        status, _, _ = self.post_json('/api/meetings/save', {'name': created['name'], 'content': 'x'}, csrf=False)
        self.assertEqual(status, 403)

        ro_server = self._start_server(read_only=True)
        status, headers, _ = self.post_json(
            '/api/meetings/save', {'name': created['name'], 'content': 'x'}, server=ro_server
        )
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('allow'), 'GET, HEAD')

        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        secret = Path(outside.name) / 'secret.md'
        secret.write_text('MEETING_SECRET', encoding='utf-8')
        (meetings_dir / 'sym.md').symlink_to(secret)

        status, _, body = self.request('GET', '/api/meetings/sym.md')
        self.assertEqual(status, 403)
        self.assertNotIn('MEETING_SECRET', body)
        status, _, _ = self.post_json('/api/meetings/save', {'name': 'sym.md', 'content': 'overwrite'})
        self.assertEqual(status, 403)
        self.assertEqual(secret.read_text(encoding='utf-8'), 'MEETING_SECRET')

        # Deleting symlinked meeting note is refused with 403 and leaves external file intact
        status, _, _ = self.post_json('/api/meetings/delete', {'name': 'sym.md'})
        self.assertEqual(status, 403)
        self.assertTrue(secret.exists())
        (meetings_dir / 'sym.md').unlink()

        # Deleting meeting note works, updates list, and rejects missing/traversal/CSRF/read-only
        status, _, home_html = self.request('GET', '/')
        self.assertIn('js-delete-meeting-note', home_html)
        status, _, body = self.post_json('/api/meetings/delete', {'name': created['name']})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'ok': True, 'deleted': created['name']})
        self.assertFalse(note_path.exists())
        status, _, _ = self.post_json('/api/meetings/delete', {'name': created['name']})
        self.assertEqual(status, 404)
        status, _, _ = self.post_json('/api/meetings/delete', {'name': '../evil.md'})
        self.assertEqual(status, 400)
        status, _, _ = self.post_json('/api/meetings/delete', {'name': collided['name']}, csrf=False)
        self.assertEqual(status, 403)
        status, headers, _ = self.post_json('/api/meetings/delete', {'name': collided['name']}, server=ro_server)
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('allow'), 'GET, HEAD')

        # Deleting private note works, renders Delete button on home & /note/, and enforces symlink/CSRF/read-only
        priv_note = self.root / 'memory/private/scratch.md'
        priv_note.write_text('# Scratch\n', encoding='utf-8')
        _, _, home_html = self.request('GET', '/')
        self.assertIn('js-delete-note', home_html)
        _, _, note_page = self.request('GET', '/note/scratch.md')
        self.assertIn('id="note-delete-btn"', note_page)
        _, _, ro_note_page = self.request('GET', '/note/scratch.md', port=ro_server.server_address[1])
        self.assertNotIn('id="note-delete-btn"', ro_note_page)

        (self.root / 'memory/private/sym-priv.md').symlink_to(secret)
        status, _, _ = self.post_json('/api/note/delete', {'name': 'sym-priv.md'})
        self.assertEqual(status, 403)
        self.assertTrue(secret.exists())
        (self.root / 'memory/private/sym-priv.md').unlink()

        status, _, _ = self.post_json('/api/note/delete', {'name': 'scratch.md'}, csrf=False)
        self.assertEqual(status, 403)
        status, _, _ = self.post_json('/api/note/delete', {'name': 'scratch.md'}, server=ro_server)
        self.assertEqual(status, 405)
        status, _, body = self.post_json('/api/note/delete', {'name': 'scratch.md'})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'ok': True, 'deleted': 'scratch.md'})
        self.assertFalse(priv_note.exists())
        status, _, _ = self.post_json('/api/note/delete', {'name': 'scratch.md'})
        self.assertEqual(status, 404)

    def test_ntfy_config_test_monitor_and_security(self):
        # Chat input has no placeholder text and rail renders ntfy bell button
        dir_path = self.root / '.staff/directory.sqlite3'
        create_directory_db(dir_path)
        with closing(sqlite3.connect(dir_path)) as db:
            db.execute(
                'INSERT INTO directory VALUES (?,?,?,?)',
                ('chief', 'thr_ntfy', 'Chief of Staff', '2026-12-19T18:00:00+00:00'),
            )
            db.commit()
        _, _, home_html = self.request('GET', '/')
        self.assertIn('id="chat-input"', home_html)
        self.assertNotIn('id="chat-input" name="message" placeholder=', home_html)
        self.assertIn('id="rail-ntfy-btn"', home_html)

        # GET /api/ntfy on fresh state returns disabled defaults
        status, headers, body = self.request('GET', '/api/ntfy')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        cfg = json.loads(body)
        self.assertFalse(cfg['enabled'])
        self.assertEqual(cfg['server_url'], 'https://ntfy.sh')
        self.assertNotIn('token', cfg)

        # Validation rejects bad topic, non-https external server, and enabled without topic
        for bad_payload in (
            {'enabled': True, 'topic': ''},
            {'enabled': True, 'topic': '../bad'},
            {'enabled': True, 'topic': 'good-topic', 'server_url': 'http://evil.example.com'},
        ):
            status, _, _ = self.post_json('/api/ntfy', bad_payload)
            self.assertEqual(status, 400, bad_payload)

        # Save valid config with secret token; GET never returns raw token
        status, _, body = self.post_json(
            '/api/ntfy',
            {
                'enabled': True,
                'topic': 'staff-test-topic',
                'server_url': 'https://ntfy.sh',
                'token': 'tk_secret_value',
                'dashboard_url': 'http://100.107.36.3:8765',
                'notify_replies': True,
                'notify_meetings': True,
            },
        )
        self.assertEqual(status, 200)
        saved = json.loads(body)
        self.assertTrue(saved['enabled'])
        self.assertTrue(saved['has_token'])
        self.assertNotIn('token', saved)
        self.assertNotIn('tk_secret_value', body)
        cfg_file = self.root / '.staff/ntfy.json'
        self.assertEqual(cfg_file.stat().st_mode & 0o077, 0)

        # POST /api/ntfy/test sends using stored secret token
        status, _, body = self.post_json('/api/ntfy/test', {})
        self.assertEqual(status, 200)
        self.assertEqual(len(self.ntfy_calls), 1)
        self.assertEqual(self.ntfy_calls[0]['topic'], 'staff-test-topic')
        self.assertEqual(self.ntfy_calls[0]['token'], 'tk_secret_value')

        # NtfyError returns 503; CSRF and read-only return 403 and 405
        self.ntfy_handler = lambda **kw: (_ for _ in ()).throw(dashboard.NtfyError('upstream down'))
        status, _, _ = self.post_json('/api/ntfy/test', {})
        self.assertEqual(status, 503)
        self.ntfy_handler = self._default_fake_ntfy

        status, _, _ = self.post_json('/api/ntfy', {'enabled': False}, csrf=False)
        self.assertEqual(status, 403)
        ro_server = self._start_server(read_only=True)
        status, headers, _ = self.post_json('/api/ntfy', {'enabled': False}, server=ro_server)
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('allow'), 'GET, HEAD')

        # NtfyMonitor dispatches 1-min meeting alert (once) and new chat reply / waiting alerts
        (self.root / '.staff/calendar_cache.json').write_text(
            json.dumps({
                'synced_at': '2026-12-22T11:00:00-05:00',
                'events': [{
                    'event_id': 'evt-1',
                    'title': 'Weekly Sync',
                    'start': '2026-12-22T12:00:00-05:00',
                    'end': '2026-12-22T12:30:00-05:00',
                    'video_url': 'https://teams.microsoft.com/meet/123',
                    'video_label': 'Join Teams',
                }],
            }),
            encoding='utf-8',
        )
        t3_state = {
            'status': 'idle',
            'waiting': False,
            'msgs': [{'role': 'assistant', 'runId': 'r1', 'text': 'Initial message'}],
        }
        self.t3_handler = lambda argv, cwd, prompt=None, timeout=20: {
            'thread': {'threadId': 'thr_ntfy', 'title': 'Chief of Staff', 'status': t3_state['status'], 'waitingForInput': t3_state['waiting']},
            'messages': list(t3_state['msgs']),
        }

        self.ntfy_calls.clear()
        t_minus_1m = datetime(2026, 12, 22, 11, 59, 5, tzinfo=TZ)
        # First poll: fires 1-min meeting push, initializes chat baseline (no chat spam)
        sent1 = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(len(sent1), 1)
        self.assertEqual(sent1[0][0], 'meeting')
        self.assertEqual(self.ntfy_calls[-1]['click'], 'https://teams.microsoft.com/meet/123')
        self.assertEqual(self.ntfy_calls[-1]['actions'][0]['label'], 'Join Teams')

        # Second poll at same time: no duplicate meeting alert
        sent2 = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(sent2, [])

        # New assistant reply triggers reply push
        t3_state['msgs'].append({'role': 'assistant', 'runId': 'r2', 'text': '**Done.** Check [rtm.md](/tmp/rtm.md).'})
        sent3 = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(sent3, [('reply', 'chief')])
        self.assertEqual(self.ntfy_calls[-1]['message'], 'Done. Check rtm.md.')

        # Waiting-for-input triggers priority 4 warning when chat is NOT active
        t3_state['waiting'] = True
        sent4 = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(sent4, [('waiting', 'chief')])
        self.assertEqual(self.ntfy_calls[-1]['priority'], 4)

        # Active chat window suppresses ntfy reply pushes, and ?presence=0 re-enables them
        t3_state['waiting'] = False
        self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        status, _, _ = self.request('GET', '/api/chat/chief?messages=5&active=1')
        self.assertEqual(status, 200)
        self.assertTrue(self.server.ntfy_monitor.is_chat_active('chief'))
        t3_state['msgs'].append({'role': 'assistant', 'runId': 'r3', 'text': 'Seen live on screen.'})
        sent_suppressed = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(sent_suppressed, [])

        # Blur / tab hide sends ?presence=0 without invoking T3 CLI, re-enabling ntfy pushes
        t3_calls_before = len(self.t3_calls)
        status, _, _ = self.request('GET', '/api/chat/chief?presence=0')
        self.assertEqual(status, 200)
        self.assertEqual(len(self.t3_calls), t3_calls_before)
        self.assertFalse(self.server.ntfy_monitor.is_chat_active('chief'))
        t3_state['msgs'].append({'role': 'assistant', 'runId': 'r4', 'text': 'Reply while away.'})
        sent_resumed = self.server.ntfy_monitor.poll_once(now=t_minus_1m)
        self.assertEqual(sent_resumed, [('reply', 'chief')])
        self.assertEqual(self.ntfy_calls[-1]['message'], 'Reply while away.')

        # Clear token works and symlinked ntfy.json is refused with 403
        status, _, body = self.post_json('/api/ntfy', {'clear_token': True})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)['has_token'])

        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        ext = Path(outside.name) / 'ntfy.json'
        ext.write_text('{}', encoding='utf-8')
        cfg_file.unlink()
        cfg_file.symlink_to(ext)
        status, _, _ = self.request('GET', '/api/ntfy')
        self.assertEqual(status, 403)

    def test_chat_summary_expand_and_reconnect_assets(self):
        # Bind 'chief' and 'briefings' threads in directory.sqlite3
        (self.root / '.staff').mkdir(exist_ok=True)
        with sqlite3.connect(str(self.root / '.staff/directory.sqlite3')) as con:
            con.execute(
                'CREATE TABLE IF NOT EXISTS directory (role TEXT PRIMARY KEY, thread TEXT, title TEXT, created TEXT)'
            )
            con.execute(
                'INSERT OR REPLACE INTO directory (role, thread, title, created) VALUES (?, ?, ?, ?)',
                ('chief', 'thread-chief-1', 'Chief of Staff', '2026-12-22T11:00:00+00:00'),
            )
            con.execute(
                'INSERT OR REPLACE INTO directory (role, thread, title, created) VALUES (?, ?, ?, ?)',
                ('briefings', 'thread-brief-1', 'Daily Briefings', '2026-12-22T11:45:00+00:00'),
            )
            con.commit()

        def fake_t3(argv, cwd, prompt=None, timeout=20):
            tid = argv[1] if len(argv) > 1 else ''
            if tid == 'thread-brief-1':
                return {
                    'thread': {
                        'threadId': 'thread-brief-1',
                        'title': 'Daily Briefings',
                        'status': 'completed',
                        'waitingForInput': False,
                        'updatedAt': '2026-12-22T11:45:00Z',
                    },
                    'messages': [
                        {
                            'role': 'assistant',
                            'runId': 'brief-run-20261222',
                            'timestamp': '2026-12-22T11:45:00Z',
                            'text': 'Morning briefing ready.',
                        }
                    ],
                }
            return {
                'thread': {
                    'threadId': tid or 'thread-chief-1',
                    'title': 'Chief of Staff',
                    'status': 'completed',
                    'waitingForInput': False,
                    'updatedAt': '2026-12-22T11:00:00Z',
                },
                'messages': [
                    {'role': 'assistant', 'runId': 'chief-run-1', 'timestamp': '2026-12-22T11:00:00Z', 'text': 'Ready.'}
                ],
            }

        self.t3_handler = fake_t3
        self.t3_calls.clear()

        status, _, body = self.request('GET', '/api/chat/summary')
        self.assertEqual(status, 200)
        summary = json.loads(body)
        self.assertIn('chief', summary['roles'])
        self.assertIn('briefings', summary['roles'])
        self.assertEqual(summary['roles']['briefings']['last_assistant_key'], 'run:brief-run-20261222')
        self.assertEqual(summary['roles']['briefings']['last_assistant_at'], '2026-12-22T11:45:00Z')

        # Second immediate summary call uses cached monitor snapshots (zero extra T3 calls)
        t3_count_after_first = len(self.t3_calls)
        status, _, _ = self.request('GET', '/api/chat/summary')
        self.assertEqual(status, 200)
        self.assertEqual(len(self.t3_calls), t3_count_after_first)

        # Home HTML includes expand button; CSS & JS include expand mode, unread dots, and reconnect logic
        status, _, html_body = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('id="chat-expand-btn"', html_body)

        status, _, css_body = self.request('GET', '/style.css')
        self.assertEqual(status, 200)
        self.assertIn('.cockpit-shell.chat-expanded', css_body)
        self.assertIn('.chat-tab.has-unread', css_body)
        self.assertIn('.feedback-warn', css_body)

        status, _, js_body = self.request('GET', '/app.js')
        self.assertEqual(status, 200)
        self.assertIn('isTransientNetworkError', js_body)
        self.assertIn('pollChatSummary', js_body)
        self.assertIn('setChatExpanded', js_body)
        self.assertIn("window.addEventListener('online'", js_body)
        self.assertIn("ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing", js_body)

    def test_holiday_workshop_routes_and_csp(self):
        status, headers, html_text = self.request('GET', '/holiday')
        self.assertEqual(status, 200)
        self.assertSecurityHeaders(headers)
        self.assertIn('North Pole Labs', html_text)
        self.assertIn('id="holiday-canvas"', html_text)
        self.assertIn('src="/holiday.js"', html_text)
        self.assertIn('href="/holiday.css"', html_text)
        self.assertNotIn('onclick=', html_text)
        self.assertIn('Nakaya Crystal Chamber', html_text)
        self.assertIn('Christmas Break Unwind Checklist', html_text)

        for asset_path, ctype in (
            ('/holiday.css', 'text/css'),
            ('/holiday.js', 'application/javascript'),
        ):
            st, hdrs, raw = self.request('GET', asset_path)
            self.assertEqual(st, 200)
            self.assertSecurityHeaders(hdrs)
            self.assertIn(ctype, hdrs.get('content-type', ''))
            self.assertGreater(len(raw), 500)


if __name__ == '__main__':
    unittest.main()
