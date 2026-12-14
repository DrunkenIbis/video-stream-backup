"""Catalogue tests use retained public DR responses, not fabricated episodes."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class CatalogTest(unittest.TestCase):
    def test_retained_current_series_is_complete(self):
        self.assertIsNotNone(importlib.util.find_spec('drtv_backup'), 'Catalogue implementation missing')
        import drtv_backup as app
        data = json.loads((ROOT / 'evidence/series.json').read_text())
        calls = []
        def page(path):
            calls.append(path)
            return data
        cat = app.discover('https://www.dr.dk/drtv/serie/fantorangen-og-tallene_622115', page)
        self.assertEqual(len(cat['seasons']), 1)
        self.assertEqual(len(cat['episodes']), 11)
        self.assertEqual([x['episode_number'] for x in cat['episodes']], list(range(1, 12)))
        self.assertEqual(cat['episodes'][0]['title'], 'Fantorangen og tallene: Et stykke kage')
        self.assertEqual(cat['episodes'][-1]['title'], 'Fantorangen og tallene: Talsangen')
        self.assertEqual(len(set(x['id'] for x in cat['episodes'])), 11)
        self.assertTrue(cat['complete'])
        self.assertEqual(len(calls), 2)

class AccessTest(unittest.TestCase):
    @unittest.skipUnless(__import__('os').environ.get('DRTV_LIVE_STATE'), 'Opt-in live account test')
    def test_live_authenticated_browser_playback(self):
        import os
        import drtv_backup as app
        self.assertTrue(hasattr(app, 'BrowserPlayback'), 'Browser playback adapter missing')
        episode = app.discover(app.DEFAULT_URL)['episodes'][0]
        with app.BrowserPlayback(Path(os.environ['DRTV_LIVE_STATE']), headless=True) as browser:
            stream = browser.resolve(episode)
            self.assertEqual(stream['drm'], 'None')
            self.assertEqual(stream['language'], 'da')
            self.assertTrue(stream['url'].startswith('https://'))


    @unittest.skipUnless(__import__('os').environ.get('DRTV_LIVE_STATE'), 'Opt-in live account test')
    def test_live_cli_probe(self):
        import os
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'probe'
            run = subprocess.run([sys.executable, str(ROOT / 'drtv_backup.py'), 'probe',
                    '--state', os.environ['DRTV_LIVE_STATE'], '--limit', '1', '--output', str(output)],
                    capture_output=True, text=True, timeout=100)
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads((output / 'run-report.json').read_text())
            self.assertEqual(report['counts']['authorized'], 1)
            self.assertEqual(report['counts']['downloaded'], 0)

    def test_locked_output_is_not_modified(self):
        import drtv_backup as app
        import argparse
        import fcntl
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'catalog.json'
            target.write_text('sentinel')
            args = argparse.Namespace(output=tmp, limit=0)
            cat = {'episodes': [{'id': 'analytical'}], 'title': 'Fixture'}
            with (root / '.backup.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(app.BackupError):
                    app.run_media(args, cat)
                self.assertEqual(target.read_text(), 'sentinel')

    def test_playlist_uses_relative_paths_and_titles(self):
        import drtv_backup as app
        import tempfile
        self.assertTrue(hasattr(app, 'write_playlist'), 'Playlist writer missing')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / 'Season 01' / 'id.mp4'
            media.parent.mkdir()
            media.touch()
            report = {'episodes': [{'status': 'downloaded', 'path': str(media), 'title': 'Et stykke kage',
                                    'season_number': 1, 'episode_number': 1}]}
            app.write_playlist(root, report)
            text = (root / 'episodes.m3u8').read_text()
            self.assertIn('S01E01 - Et stykke kage', text)
            self.assertIn('Season 01/id.mp4', text)
            self.assertNotIn(str(root), text)

    def test_cli_writes_catalog_from_retained_fixture(self):
        import subprocess
        import tempfile
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'catalog.json'
            run = subprocess.run([sys.executable, str(ROOT / 'drtv_backup.py'), 'catalog',
                                  '--catalog-fixture', str(ROOT / 'evidence/series.json'),
                                  '--output', str(target)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(target.is_file(), 'CLI did not write catalog')
            self.assertEqual(len(json.loads(target.read_text())['episodes']), 11)

    def test_catalog_rejects_truncation_and_non_dr_urls(self):
        import drtv_backup as app
        with self.assertRaises(app.BackupError):
            app.complete_items({'size': 2, 'items': [{'id': 'a'}]}, 'analytical fixture')
        for url in ('https://evil.example/drtv/serie/x', 'https://www.dr.dk.evil.example/drtv/serie/x',
                    'https://www.dr.dk/drtv/serie/x?other=1'):
            with self.assertRaises(app.BackupError):
                app.catalog_path(url)

    def test_only_authenticated_current_episode_response_is_accepted(self):
        import drtv_backup as app
        self.assertTrue(hasattr(app, 'authorized_stream'), 'Authorized response parser missing')
        ep = '80ead348-7efc-4d9c-9d7a-90bafc33282d'
        url = app.API + '/account/items/' + ep + '/videos?device=web_browser'
        streams = [{'accessService': 'StandardVideo', 'drm': 'None', 'language': 'da',
                    'format': 'video/hls', 'url': 'https://media.example/master.m3u8', 'subtitles': []}]
        self.assertEqual(app.authorized_stream(ep, url, 200, True, streams), streams[0])
        for status, auth, target, payload in [(401, False, url, streams), (200, False, url, streams),
              (200, True, url.replace(ep, 'wrong-id'), streams),
              (200, True, url, [dict(streams[0], drm='Widevine')])]:
            with self.subTest(status=status, auth=auth, target=target):
                with self.assertRaises(app.BackupError):
                    app.authorized_stream(ep, target, status, auth, payload)


if __name__ == '__main__':
    unittest.main()
