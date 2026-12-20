"""Offline tests using a simulated T3 CLI. Never touch the live directory."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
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
