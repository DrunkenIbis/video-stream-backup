import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

URL = 'https://www.dr.dk/drtv/serie/example_123'


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'private' / 'subscriptions.sqlite'

    def backend(self):
        self.assertIsNotNone(importlib.util.find_spec('subscriptions'), 'subscription backend missing')
        import subscriptions
        return subscriptions

    def test_create_persist_private_snapshot_without_destination_scan(self):
        s = self.backend()
        options = {'state': '/private/state.json', 'max_height': 720}
        with patch('drtv_backup.discover', side_effect=AssertionError('network')):
            ident = s.add_subscription(self.db, URL, self.root / 'absent', 30, options)
            options['max_height'] = 1080
            row, = s.list_subscriptions(self.db)
        self.assertEqual(row['id'], ident)
        self.assertEqual(row['url'], URL)
        self.assertEqual(row['output'], str(self.root / 'absent'))
        self.assertEqual(row['interval_minutes'], 30)
        self.assertTrue(row['enabled'])
        self.assertFalse(row['baseline_initialized'])
        self.assertEqual(row['next_check'], 0)
        self.assertEqual(row['status'], 'waiting')
        self.assertEqual(self.db.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.root / 'absent').exists())

    def test_validation_and_local_schedule_edits(self):
        s = self.backend()
        for value in (0, -1, 10081, 1.5, True, '30', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                s.add_subscription(self.db, URL, self.root, value, {})
        for url in ('https://evil.example/serie/a', URL + '?token=secret', 'file:///tmp/a'):
            with self.assertRaises(Exception):
                s.add_subscription(self.db, url, self.root, 1, {})
        ident = s.add_subscription(self.db, URL, self.root, 10080, {})
        s.update_subscription(self.db, ident, interval_minutes=2, enabled=False, due_now=True)
        row, = s.list_subscriptions(self.db)
        self.assertEqual(row['interval_minutes'], 2)
        self.assertFalse(row['enabled'])
        self.assertEqual(row['next_check'], 0)
        with self.assertRaises(ValueError):
            s.update_subscription(self.db, ident, interval_minutes=0)
        s.remove_subscription(self.db, ident)
        s.remove_subscription(self.db, ident)
        self.assertEqual(s.list_subscriptions(self.db), [])

    def test_empty_ffmpeg_uses_path_and_shorter_interval_reschedules(self):
        from contextlib import closing
        import json
        import sqlite3
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root, 10080, {'ffmpeg_location': ''})
        with closing(sqlite3.connect(self.db)) as conn, conn:
            options = json.loads(conn.execute('SELECT options FROM subscriptions WHERE id=?', (ident,)).fetchone()[0])
            conn.execute('UPDATE subscriptions SET next_check=999999 WHERE id=?', (ident,))
        self.assertIsNone(options['ffmpeg_location'])
        with patch.object(s.time, 'time', return_value=1000):
            s.update_subscription(self.db, ident, interval_minutes=2)
        self.assertEqual(s.list_subscriptions(self.db)[0]['next_check'], 1120)

    def test_bad_download_settings_rejected_at_enrolment(self):
        s = self.backend()
        for options in ({'max_height': 721}, {'max_height': True}, {'rate_limit': -1},
                        {'rate_limit': 1.5}, {'subtitle_mode': 'json'}, {'pause_min': 2, 'pause_max': 1},
                        {'pause_max': float('nan')}, {'state': ''}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                s.add_subscription(self.db, URL, self.root, 60, options)

    def test_baseline_then_only_new_ids_remain_eligible(self):
        s = self.backend()
        self.assertTrue(callable(getattr(s, 'run_once', None)), 'worker missing')
        options = {'state': '/private/state.json', 'max_height': 720}
        ident = s.add_subscription(self.db, URL, self.root, 2, options)
        options['max_height'] = 1080
        cat = {'complete': True, 'title': 'Series', 'episodes': [{'id': 'old'}]}
        with patch.object(s, 'discover', return_value=cat), patch.object(s, 'run_media', return_value=0) as media, patch.object(s.time, 'time', return_value=1000):
            self.assertEqual(s.run_once(self.db, ident), 0)
            media.assert_not_called()
            row, = s.list_subscriptions(self.db)
            self.assertTrue(row['baseline_initialized'])
            self.assertEqual(row['title'], 'Series')
            self.assertEqual(row['last_check'], 1000)
            self.assertEqual(row['next_check'], 1120)
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 0)
            media.assert_not_called()
            cat['episodes'].append({'id': 'new'})
            for _ in range(2):
                s.update_subscription(self.db, ident, due_now=True)
                self.assertEqual(s.run_once(self.db, ident), 0)
                args, forwarded = media.call_args.args
                self.assertEqual(args.episode_id, ['new'])
                self.assertEqual(args.max_height, 720)
                self.assertEqual(args.state, '/private/state.json')
                self.assertEqual(args.limit, 0)
                self.assertEqual(args.command, 'backup')
                self.assertTrue(args.keep_going)
                self.assertFalse(args.show_browser)
                self.assertIs(forwarded, cat)
            self.assertEqual(media.call_count, 2)

    def test_failed_checks_retry_without_baseline_or_secret_leak(self):
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root, 1, {})
        def fail(url):
            row, = s.list_subscriptions(self.db)
            self.assertEqual(row['next_check'], 1060)
            raise RuntimeError('https://signed.example/?secret=TOKEN')
        with patch.object(s.time, 'time', return_value=1000), patch.object(s, 'discover', side_effect=fail):
            self.assertEqual(s.run_once(self.db, ident), 1)
        row, = s.list_subscriptions(self.db)
        self.assertFalse(row['baseline_initialized'])
        self.assertEqual(row['next_check'], 1060)
        self.assertIn('RuntimeError', row['status'])
        self.assertNotIn('TOKEN', row['status'])
        cat = {'complete': False, 'title': 'Partial', 'episodes': [{'id': 'old'}]}
        s.update_subscription(self.db, ident, due_now=True)
        with patch.object(s, 'discover', return_value=cat):
            self.assertEqual(s.run_once(self.db, ident), 1)
        self.assertFalse(s.list_subscriptions(self.db)[0]['baseline_initialized'])
        cat['complete'] = True
        s.update_subscription(self.db, ident, due_now=True)
        with patch.object(s, 'discover', return_value=cat), patch.object(s, 'run_media', side_effect=KeyboardInterrupt):
            self.assertEqual(s.run_once(self.db, ident), 0)
            cat['episodes'].append({'id': 'new'})
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 130)
        self.assertTrue(s.list_subscriptions(self.db)[0]['baseline_initialized'])
        s.update_subscription(self.db, ident, due_now=True)
        with patch.object(s, 'discover', return_value=cat), patch.object(s, 'run_media', return_value=1) as media:
            self.assertEqual(s.run_once(self.db, ident), 1)
            self.assertEqual(media.call_args.args[0].episode_id, ['new'])

    def test_lock_due_disabled_missing_and_removal_during_check(self):
        import fcntl
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root, 1, {})
        cat = {'complete': True, 'title': 'Series', 'episodes': [{'id': 'old'}]}
        # A separate open file description models another process/window.
        with open(str(self.db) + '.lock', 'w') as lock, patch.object(s, 'discover', return_value=cat) as discover:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(s.run_once(self.db, ident), 0)
            discover.assert_not_called()
            import subprocess
            import sys
            other = subprocess.run([sys.executable, s.__file__, '--db', str(self.db), '--id', str(ident)], capture_output=True, text=True, timeout=10)
            self.assertEqual(other.returncode, 0)
            self.assertFalse(s.list_subscriptions(self.db)[0]['baseline_initialized'])
        with patch.object(s, 'discover', return_value=cat) as discover:
            self.assertEqual(s.run_once(self.db, ident), 0)
            self.assertEqual(s.run_once(self.db, ident), 0)
            self.assertEqual(discover.call_count, 1)
            s.update_subscription(self.db, ident, enabled=False, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 0)
            self.assertEqual(discover.call_count, 1)
            s.update_subscription(self.db, ident, enabled=True, due_now=True)
            def remove(url):
                s.remove_subscription(self.db, ident)
                return cat
            discover.side_effect = remove
            self.assertEqual(s.run_once(self.db, ident), 0)
            self.assertEqual(s.run_once(self.db, ident), 0)
            self.assertEqual(s.list_subscriptions(self.db), [])

    def test_destination_missing_or_changed_fails_closed(self):
        import sqlite3
        s = self.backend()
        dest = self.root / 'mount'
        ident = s.add_subscription(self.db, URL, dest, 1, {})
        cat = {'complete': True, 'title': 'Series', 'episodes': [{'id': 'old'}]}
        with patch.object(s, 'discover', return_value=cat), patch.object(s, 'run_media', return_value=0) as media:
            self.assertEqual(s.run_once(self.db, ident), 1)
            self.assertFalse(dest.exists())
            self.assertFalse(s.list_subscriptions(self.db)[0]['baseline_initialized'])
            dest.mkdir()
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 0)
            from contextlib import closing
            with closing(sqlite3.connect(self.db)) as conn, conn:
                self.assertEqual(conn.execute('SELECT device FROM subscriptions').fetchone()[0], dest.stat().st_dev)
                conn.execute('UPDATE subscriptions SET device=device+1')
            cat['episodes'].append({'id': 'new'})
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 1)
            media.assert_not_called()
            dest.rmdir()
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 1)
            self.assertFalse(dest.exists())
            self.assertTrue(s.list_subscriptions(self.db)[0]['baseline_initialized'])

    def test_cli_restart_persistence_and_sanitized_output(self):
        import json
        import subprocess
        import sys
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root / 'absent', 1, {})
        script = str(Path(s.__file__).resolve())
        result = subprocess.run([sys.executable, script, '--db', str(self.db), '--id', str(ident)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('Traceback', result.stderr)
        self.assertIn('FileNotFoundError', result.stdout)
        self.assertGreater(s.list_subscriptions(self.db)[0]['next_check'], 0)
        result = subprocess.run([sys.executable, '-c',
            'import json,subscriptions,sys; print(json.dumps(subscriptions.list_subscriptions(sys.argv[1])))', str(self.db)],
            capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)[0]['id'], ident)

    def test_worker_does_not_emit_engine_secrets(self):
        import contextlib
        import io
        import logging
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root, 1, {})
        cat = {'complete': True, 'title': 'Series', 'episodes': [{'id': 'old'}]}
        with patch.object(s, 'discover', return_value=cat):
            self.assertEqual(s.run_once(self.db, ident), 0)
            cat['episodes'].append({'id': 'new'})
            s.update_subscription(self.db, ident, due_now=True)
            def noisy(*args):
                logging.getLogger('drtv').error('signed SECRET')
                print('signed SECRET')
                raise RuntimeError('signed SECRET')
            output = io.StringIO()
            handler = logging.StreamHandler(output)
            logging.getLogger().addHandler(handler)
            self.addCleanup(logging.getLogger().removeHandler, handler)
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output), patch.object(s, 'run_media', side_effect=noisy):
                self.assertEqual(s.run_once(self.db, ident), 1)
            self.assertNotIn('SECRET', output.getvalue())

    def test_real_engine_verifies_existing_new_episode_without_redownload(self):
        import json
        import shutil
        import sys
        if not importlib.util.find_spec('yt_dlp'):
            self.skipTest('Media integration requires backend .venv (yt_dlp)')
        from test_media_backup import MediaTests
        import drtv_backup
        fixture = MediaTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ffmpeg = '/home/test/.hermes/tools/ffmpeg-9.0.1-linux-x64/bin'
        if not Path(ffmpeg, 'ffmpeg').exists():
            ffmpeg = str(Path(shutil.which('ffmpeg')).parent)
        with patch.dict(os.environ, {'PATH': ffmpeg + os.pathsep + os.environ['PATH']}):
            fixture.make_hls()
        s = self.backend()
        ident = s.add_subscription(self.db, URL, self.root, 1, {'ffmpeg_location': ffmpeg})
        old = dict(id='old', title='Old', series='Series', season_number=1, episode_number=1, duration=2)
        new = dict(old, id='new', title='New', episode_number=2)
        cat = dict(complete=True, title='Series', episodes=[old])
        with patch.object(s, 'discover', return_value=cat), patch.object(drtv_backup, 'BrowserPlayback') as browser:
            browser.return_value.__enter__.return_value.resolve.return_value = {
                'url': fixture.base + 'master.m3u8', 'language': 'da', 'drm': 'None',
                'format': 'video/hls', 'subtitles': []}
            self.assertEqual(s.run_once(self.db, ident), 0)
            browser.assert_not_called()
            cat['episodes'].append(new)
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 0)
            report = json.loads((self.root / 'run-report.json').read_text())
            self.assertEqual(report['counts']['downloaded'], 1)
            path = Path(report['episodes'][0]['path'])
            before = path.read_bytes(), path.stat().st_mtime_ns
            requests = len([p for p, _ in fixture.requests if p.endswith('.ts')])
            s.update_subscription(self.db, ident, due_now=True)
            self.assertEqual(s.run_once(self.db, ident), 0)
            report = json.loads((self.root / 'run-report.json').read_text())
            self.assertEqual(report['counts']['skipped'], 1)
            self.assertEqual([ep['id'] for ep in report['episodes']], ['new'])
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
            self.assertEqual(len([p for p, _ in fixture.requests if p.endswith('.ts')]), requests)

    def test_options_are_complete_immutable_snapshot_and_reject_unknown_fields(self):
        import json
        import sqlite3
        from contextlib import closing
        s = self.backend()
        with self.assertRaises(ValueError):
            s.add_subscription(self.db, URL, self.root, 1, {'episode_id': ['old']})
        ident = s.add_subscription(self.db, URL, self.root, 1, {})
        with closing(sqlite3.connect(self.db)) as conn:
            saved = json.loads(conn.execute('SELECT options FROM subscriptions WHERE id=?', (ident,)).fetchone()[0])
        self.assertEqual(set(saved), {'state', 'ffmpeg_location', 'subtitle_mode', 'max_height', 'rate_limit', 'pause_min', 'pause_max'})
        self.assertTrue(os.path.isabs(saved['state']))


if __name__ == '__main__':
    unittest.main()
