"""Transfer controls: synthetic localhost media and isolated scheduling."""
import inspect
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import drtv_backup as cli
import media_backup as media
import test_media_backup as media_fixtures


class PauseTests(unittest.TestCase):
    def test_countdown_uses_monotonic_and_bounded_sleeps(self):
        self.assertTrue(hasattr(cli, 'pause_between_episodes'))
        now = [100.0]
        sleeps = []
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        with patch.object(cli.random, 'uniform', return_value=65) as draw, patch.object(cli.time, 'monotonic', side_effect=lambda: now[0]), patch.object(cli.time, 'sleep', side_effect=sleep), self.assertLogs(cli.LOG, level='INFO') as logs:
            cli.pause_between_episodes(60, 70)
        draw.assert_called_once_with(60, 70)
        self.assertEqual(sleeps, [30, 30, 5])
        self.assertTrue(all('PAUSE:' in line for line in logs.output))
        self.assertTrue(any('65' in line and 'next=' in line for line in logs.output))

    def test_real_sigint_interrupts_sleep(self):
        import signal
        import subprocess
        import sys
        script = "import logging; import drtv_backup as cli; logging.basicConfig(level=logging.INFO); cli.pause_between_episodes(3600, 3600)"
        with subprocess.Popen([sys.executable, '-u', '-c', script], cwd=Path(cli.__file__).parent,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                # Wait for the pause announcement, not for the hour-long timer.
                import selectors
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stderr, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=5), 'Pause did not start')
                self.assertIn('PAUSE:', process.stderr.readline())
                process.send_signal(signal.SIGINT)
                _, error = process.communicate(timeout=5)
                self.assertEqual(process.returncode, -signal.SIGINT)
                self.assertIn('KeyboardInterrupt', error)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_zero_fixed_invalid_and_interruption(self):
        self.assertTrue(hasattr(cli, 'pause_between_episodes'))
        with patch.object(cli.time, 'sleep') as sleep:
            cli.pause_between_episodes(0, 0)
            sleep.assert_not_called()
            for low, high in [(-1, 0), (2, 1), (0, float('inf')), (float('nan'), 1)]:
                with self.subTest(low=low, high=high), self.assertRaises(ValueError):
                    cli.pause_between_episodes(low, high)
        with patch.object(cli.random, 'uniform', return_value=60) as draw, patch.object(cli.time, 'sleep', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                cli.pause_between_episodes(60, 60)
            draw.assert_called_once_with(60, 60)


class SchedulingTests(unittest.TestCase):
    def run_scenario(self, statuses, extra=(), interrupt=False):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            episodes = [dict(id=str(i), title=f'Episode {i}', season_number=1, episode_number=i + 1) for i in range(len(statuses))]
            cat = dict(title='Synthetic', episodes=episodes)
            def resolve(ep):
                events.append(('authorize', ep['id']))
                if statuses[int(ep['id'])] == 'failed':
                    raise cli.BackupError('Synthetic authorization failure')
                return dict(url='http://localhost/unused', language='da', drm='None')
            def download(ep, url, folder, **kwargs):
                events.append(('download', ep['id'], kwargs['rate_limit'], kwargs['subtitle_mode']))
                return dict(status=statuses[int(ep['id'])], path=str(root / (ep['id'] + '.mp4')))
            def pause(low, high):
                report = json.loads((root / 'run-report.json').read_text())
                events.append(('pause', low, high, report['episodes'][-1]['id']))
                self.assertTrue((root / 'episodes.m3u8').exists())
                if interrupt:
                    raise KeyboardInterrupt
            with patch.object(cli, 'discover', return_value=cat), patch.object(cli, 'BrowserPlayback') as browser, patch.object(media, 'download_episode', side_effect=download), patch.object(cli, 'pause_between_episodes', side_effect=pause, create=True), patch.object(cli.logging, 'basicConfig'), patch.object(cli.logging, 'FileHandler'), patch.object(cli.LOG, 'error'), patch.object(cli.LOG, 'warning'):
                browser.return_value.__enter__.return_value.resolve.side_effect = resolve
                try:
                    code = cli.main(['backup', '--output', tmp, '--log-file', str(root / 'run.log'), *extra])
                except SystemExit as exc:
                    self.fail(f'Transfer CLI arguments rejected: {exc}')
            return code, events

    def test_selected_sequence_reports_before_pause_before_authorization(self):
        code, events = self.run_scenario(['downloaded', 'skipped', 'failed', 'downloaded', 'downloaded'], ['--keep-going', '--rate-limit', '12345', '--pause-min', '60', '--pause-max', '120', '--subtitle-mode', 'sidecar'])
        self.assertEqual(code, 1)
        self.assertEqual(events, [('authorize', '0'), ('download', '0', 12345, 'sidecar'), ('pause', 60, 120, '0'), ('authorize', '1'), ('download', '1', 12345, 'sidecar'), ('authorize', '2'), ('authorize', '3'), ('download', '3', 12345, 'sidecar'), ('pause', 60, 120, '3'), ('authorize', '4'), ('download', '4', 12345, 'sidecar')])

    def test_defaults_limit_failed_stop_and_interrupt(self):
        code, events = self.run_scenario(['downloaded', 'downloaded'])
        self.assertEqual(code, 0)
        self.assertTrue(all(e[2:] == (0, 'both') for e in events if e[0] == 'download'))
        self.assertFalse(any(e[0] == 'pause' for e in events))
        code, events = self.run_scenario(['downloaded', 'downloaded'], ['--limit', '1', '--pause-min', '60', '--pause-max', '60'])
        self.assertEqual(code, 0)
        self.assertFalse(any(e[0] == 'pause' for e in events))
        code, events = self.run_scenario(['failed', 'downloaded'], ['--pause-max', '60'])
        self.assertEqual((code, events), (1, [('authorize', '0')]))
        code, events = self.run_scenario(['downloaded', 'downloaded'], ['--pause-max', '60'], interrupt=True)
        self.assertEqual(code, 130)
        self.assertEqual([e for e in events if e[0] == 'authorize'], [('authorize', '0')])

    def test_invalid_cli_controls_rejected_before_network(self):
        with patch.object(cli, 'discover') as discover, patch.object(cli, 'interactive_login') as login:
            for flags in [ ['--rate-limit', '-1'], ['--rate-limit', '1.2'], ['--rate-limit', 'nan'], ['--pause-min', '-1'], ['--pause-max', '-1'], ['--pause-min', 'nan'], ['--pause-max', 'inf'], ['--pause-min', '2', '--pause-max', '1'] ]:
                with self.subTest(flags=flags), self.assertRaises(SystemExit) as error:
                    cli.main(['backup', *flags])
                self.assertEqual(error.exception.code, 2)
            discover.assert_not_called()
            login.assert_not_called()


class RateTests(unittest.TestCase):
    def test_rate_validation_before_io(self):
        self.assertIn('rate_limit', inspect.signature(media.download_episode).parameters)
        with tempfile.TemporaryDirectory() as tmp, patch.object(media, 'inspect_manifest') as network:
            for value in [-1, 1.5, float('nan'), float('inf'), '20', True, None]:
                with self.subTest(value=value), self.assertRaises(media.MediaBackupError):
                    media.download_episode({'id': 'invalid'}, 'http://localhost/unused', Path(tmp) / 'out', rate_limit=value)
            network.assert_not_called()
            self.assertFalse((Path(tmp) / 'out').exists())

    def test_real_throttle_and_unlimited_default(self):
        self.assertIn('rate_limit', inspect.signature(media.download_episode).parameters)
        fixture = media_fixtures.MediaTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.make_hls()
        size = sum(p.stat().st_size for p in fixture.root.glob('*.ts'))
        rate = max(1, size // 4)
        options = []
        original = media.yt_dlp.YoutubeDL.__init__
        def observe(ydl, params, *args, **kwargs):
            options.append(dict(params))
            original(ydl, params, *args, **kwargs)
        with patch.object(media.yt_dlp.YoutubeDL, '__init__', observe):
            started = time.monotonic()
            result = media.download_episode({'id': 'throttled', 'duration': 2}, fixture.base + 'master.m3u8', fixture.root / 'limited', rate_limit=rate)
            elapsed = time.monotonic() - started
            unlimited = media.download_episode({'id': 'unlimited', 'duration': 2}, fixture.base + 'master.m3u8', fixture.root / 'unlimited')
        self.assertGreaterEqual(elapsed, size / rate * 0.8)
        self.assertEqual([o['ratelimit'] for o in options], [rate, None])
        self.assertEqual([o['concurrent_fragment_downloads'] for o in options], [1, 1])
        for item in (result, unlimited):
            self.assertEqual(item['status'], 'downloaded')
            record = json.loads(Path(item['path']).with_suffix('.verified.json').read_text())
            self.assertTrue(record['full_decode'])
            self.assertEqual(record['subtitle_mode'], 'both')
        print(f'Local throttle verified: {size} media bytes, {rate} B/s, elapsed {elapsed:.3f}s')
