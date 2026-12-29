"""Offline tests using a simulated T3 CLI. Never touch the live directory."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
from unittest.mock import patch
import bootstrap as b


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for _, path in b.ROLES.values():
            f = root / path
            f.parent.mkdir(exist_ok=True)
            f.touch()
        m = patch.multiple(b, ROOT=root, PRIVATE=root/'.staff', t3=self.fake)
        m.start()
        self.addCleanup(m.stop)
        self.db = b.connect()
        self.addCleanup(self.db.close)
        self.live = {'original': dict(title='First-session rehearsal',threadId='original')}
        self.messages = []
        self.sent = 0
        self.busy = False
        self.lose = False

    def fake(self, cmd, *args, prompt=None, timeout=None):
        if cmd == 'list':
            return list(self.live.values())
        if cmd == 'show':
            return dict(thread=dict(**self.live[args[0]], status='completed',
                                    pendingRequestCount=int(self.busy)), messages=self.messages)
        if cmd == 'start':
            tid = str(len(self.live))
            self.live[tid] = dict(title=args[args.index('--title')+1], threadId=tid)
            if self.lose:
                raise RuntimeError('connection lost after start')
            return self.live[tid]
        if cmd == 'send':
            self.sent += 1
            reply = prompt.split()[0] + ' reference result'
            self.messages = [dict(role='user',runId='R',text=prompt),
                             dict(role='assistant',runId='R',text=reply)]
            if self.lose:
                raise RuntimeError('connection lost after send')
            return dict(threadId=args[0],status='completed',runId='R',reply=reply)
        self.fail(cmd)

    def boot(self, apply=True):
        with redirect_stdout(StringIO()):
            b.bootstrap(self.db, apply, {'briefings':'original'})

    def send(self):
        return b.dispatch(self.db, 'trial', 'engineering', 'offline test', 10)

    def test_preview_and_two_starts(self):
        self.boot(False)
        self.assertEqual(len(self.live), 1)
        self.boot()
        self.boot()
        self.assertEqual(len(self.live), 7)
        self.assertEqual(self.db.execute('select count(*) from directory').fetchone()[0], 7)

    def test_lost_creation_response(self):
        self.lose = True
        with self.assertRaises(RuntimeError):
            self.boot()
        self.lose = False
        self.boot()
        self.assertEqual(len(self.live), 7)

    def test_reopen_state(self):
        self.boot()
        ans = self.send()
        with b.closing(b.connect()) as other:
            self.assertEqual(b.collect(other,'trial')['reply'],ans['reply'])
            with self.assertRaises(sqlite3.IntegrityError):
                b.dispatch(other,'trial','engineering','x',10)
        self.assertEqual(self.sent,1)

    def test_question_and_busy(self):
        self.boot()
        self.busy = True
        with self.assertRaises(ValueError):
            self.send()
        self.busy = False
        for row in self.live.values():
            row['waitingForInput'] = True
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.sent,0)

    def test_unrelated_reply_is_never_collected(self):
        self.boot()
        self.lose = True
        with self.assertRaises(RuntimeError):
            self.send()
        self.messages[1]['runId'] = 'unrelated'
        with self.assertRaises(ValueError):
            b.collect(self.db, 'trial')
        self.messages[1]['runId'] = 'R'
        with self.assertRaises(sqlite3.IntegrityError):
            b.dispatch(self.db, 'second', 'engineering', 'x', 10)
        self.assertEqual(b.collect(self.db, 'trial')['state'], 'returned')
        self.assertEqual(self.sent,1)

    def test_ambiguous_titles(self):
        self.live.update({i: dict(title='Engineering Director',threadId=i) for i in ('a','b')})
        with self.assertRaises(ValueError):
            self.boot(False)

    def test_protected_routes(self):
        for r in ('chief','briefings'):
            with self.assertRaises(ValueError):
                b.dispatch(self.db, 'trial', r, 'x', 10)

    def test_active_cli_prefers_live_serve_over_stale_service_launcher(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            old_bin = home / '.t3/runtime/versions/0.1.18-nightly.1/t3'
            new_bin = home / '.t3/runtime/versions/0.1.19-nightly.2/t3'
            old_bin.parent.mkdir(parents=True)
            new_bin.parent.mkdir(parents=True)
            old_bin.write_text('', encoding='utf-8')
            new_bin.write_text('', encoding='utf-8')
            fake_proc = {
                '101': (old_bin, [str(old_bin), '__service-launcher']),
                '202': (new_bin, [str(new_bin), 'serve']),
                '203': (new_bin, [str(new_bin), '__process-launcher']),
            }
            orig_resolve = Path.resolve

            def fake_resolve(path_obj, strict=False):
                parts = path_obj.parts
                if len(parts) == 4 and parts[1] == 'proc' and parts[3] == 'exe' and parts[2] in fake_proc:
                    return fake_proc[parts[2]][0]
                return orig_resolve(path_obj, strict=strict)

            with mock.patch.object(Path, 'home', return_value=home), \
                 mock.patch.object(b.shutil, 'which', return_value='/usr/bin/pgrep'), \
                 mock.patch.object(b.subprocess, 'run', return_value=mock.Mock(stdout='101\n202\n203\n')), \
                 mock.patch.object(Path, 'resolve', fake_resolve), \
                 mock.patch.object(b, '_proc_cmdline', side_effect=lambda pid: fake_proc[str(pid)][1]):
                self.assertEqual(b.active_cli(), str(new_bin))
