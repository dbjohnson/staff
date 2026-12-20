"""Exercise the actual CLI in isolated checkouts across new processes."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class QueueTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copy(Path(__file__).resolve().parents[1] / 'staff.py', self.root)

    def call(self, *args, fail=False):
        result = subprocess.run([sys.executable, 'staff.py', *args], cwd=self.root,
                                capture_output=True, text=True)
        if fail:
            self.assertNotEqual(result.returncode, 0)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def add(self, *args, fail=False):
        return self.call('add', 'demo-review', '--action', 'Verify draft', '--owner', 'Bryan',
                         '--source', 'synthetic-1', *args, fail=fail)

    def test_fresh_process(self):
        self.assertEqual(self.call('context')['items'], [])
        item = self.add('--status', 'waiting', '--check', '2027-01-03')
        state = self.call('context')
        self.assertEqual(state['timezone'], 'America/Detroit')
        self.assertEqual(state['items'], [item])
        self.assertIsNone(item['due'])
        self.assertEqual(item['review_on'], '2027-01-03')
        self.assertEqual((self.root / '.staff/staff.sqlite3').stat().st_mode & 0o077, 0)

    def test_closed_stays_closed(self):
        self.add()
        self.call('update', 'demo-review', '--status', 'done', '--source', 'synthetic-2',
                  '--reason', 'checked')
        self.assertIn('exists', self.add(fail=True))
        self.assertEqual(self.call('context')['items'], [])
        self.assertEqual(self.call('all')['items'][0]['status'], 'done')
        history = self.call('history', 'demo-review')
        self.assertEqual([r['reason'] for r in history], ['created', 'checked'])

    def test_update_and_replay(self):
        self.add('--due', '2027-02-01')
        for _ in range(2):
            item = self.call('update', 'demo-review', '--due', 'clear', '--status', 'decision',
                             '--source', 'synthetic-2', '--reason', 'date withdrawn')
        self.assertIsNone(item['due'])
        self.assertEqual(item['action'], 'Verify draft')
        self.assertEqual(len(self.call('history', 'demo-review')), 2)

    def test_bad_input(self):
        self.add('--due', '2027-02-29', fail=True)
        self.call('update', 'unknown', '--source', 'demo', '--reason', 'test', fail=True)
        self.assertEqual(self.call('all')['items'], [])


if __name__ == '__main__':
    unittest.main()
