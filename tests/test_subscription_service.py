import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]

class SubscriptionServiceTests(unittest.TestCase):
    def test_pause_cancels_active_check_process(self):
        import threading
        from subscriptions import add_subscription, update_subscription
        from subscription_service import _execute
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'subscriptions.sqlite3'
            ready, cancelled = Path(d)/'ready', Path(d)/'cancelled'
            identity = add_subscription(db, 'https://www.dr.dk/drtv/serie/test_1', d, 60,
                                        dict(state=str(Path(d)/'state.json')))
            stop = threading.Event()
            def pause():
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not ready.exists():
                    time.sleep(.02)
                update_subscription(db, identity, enabled=False)
            thread = threading.Thread(target=pause)
            thread.start()
            timer = threading.Timer(7, stop.set)
            timer.start()
            code = (f'from pathlib import Path;import time\nPath({str(ready)!r}).touch()\n'
                    f'try: time.sleep(60)\nexcept KeyboardInterrupt: Path({str(cancelled)!r}).touch()\n')
            try:
                result = _execute(db, identity, stop, [sys.executable, '-c', code])
            finally:
                timer.cancel()
                thread.join(timeout=7)
            self.assertEqual(result, 0)
            self.assertTrue(cancelled.exists())

    def test_detached_worker_survives_parent_exit_and_releases_lock(self):
        self.assertIsNotNone(importlib.util.find_spec('subscription_service'), 'Headless service missing')
        from subscription_service import service_running
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / 'subscriptions.sqlite3'
            code = ('from subscription_service import ensure_background;'
                    f'p=ensure_background({str(db)!r}, {sys.executable!r});print(p.pid)')
            parent = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=10)
            self.assertEqual(parent.returncode, 0, parent.stderr)
            pid = int(parent.stdout.strip())
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not service_running(db):
                    time.sleep(.05)
                self.assertTrue(service_running(db), 'Worker must survive its launcher exiting')
                duplicate = subprocess.run([sys.executable, str(ROOT/'subscription_service.py'), '--db', str(db),
                                            'serve', '--poll-seconds', '.1'], capture_output=True, timeout=5)
                self.assertEqual(duplicate.returncode, 0)
            finally:
                os.kill(pid, signal.SIGTERM)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and service_running(db):
                    time.sleep(.05)
            self.assertFalse(service_running(db))

    def test_management_cli_persists_interval_and_pause(self):
        self.assertIsNotNone(importlib.util.find_spec('subscription_service'), 'Headless service missing')
        import json
        with tempfile.TemporaryDirectory() as d:
            base = [sys.executable, str(ROOT/'subscription_service.py'), '--db', str(Path(d)/'state.sqlite3')]
            def call(*args):
                result = subprocess.run(base + list(args), capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout
            identity = call('add', 'https://www.dr.dk/drtv/serie/test_1', '--output', d,
                            '--state', str(Path(d)/'browser.json'), '--interval-minutes', '17').strip()
            rows = json.loads(call('list'))
            self.assertEqual(rows[0]['interval_minutes'], 17)
            self.assertFalse(rows[0]['baseline_initialized'])
            call('pause', identity)
            self.assertFalse(json.loads(call('list'))[0]['enabled'])
            call('resume', identity)
            self.assertTrue(json.loads(call('list'))[0]['enabled'])
            call('remove', identity)
            self.assertEqual(json.loads(call('list')), [])
