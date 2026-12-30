"""Standalone public catalogue; no real media or account access."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import drtv_backup as cli
from episode_files import episode_stem
from episode_status import scan_episode_status

URL = 'https://www.dr.dk/drtv/program/paw-patrol-_-ready-race-rescue_634949'
FIXTURE = Path(__file__).parent / 'fixtures' / 'program.json'


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text())

    def catalog(self):
        return cli.discover(URL, lambda p: self.data)

    def test_exact_program_isolated_with_real_identity_and_art(self):
        fetch = Mock(return_value=self.data)
        cat = cli.discover(URL, fetch)
        fetch.assert_called_once_with('/program/paw-patrol-_-ready-race-rescue_634949')
        self.assertTrue(cat['complete'])
        self.assertEqual(cat['seasons'], [])
        self.assertEqual(len(cat['episodes']), 1)
        ep = cat['episodes'][0]
        self.assertEqual(ep['content_type'], 'program')
        self.assertEqual(ep['id'], '9917cb78-0ac2-4563-aa93-b5516aafc00a')
        self.assertEqual(ep['duration'], 2536)
        self.assertEqual(ep['title'], 'Paw Patrol - Ready Race Rescue')
        self.assertEqual((ep['season_number'], ep['episode_number']), (None, None))
        self.assertEqual(ep['webpage_url'], URL)
        self.assertEqual(ep['watch_url'], URL.replace('/program/', '/se/'))
        self.assertEqual(ep['artwork']['poster'], self.data['item']['images']['poster'])
        self.assertEqual(ep['metadata_artwork']['poster']['source'], 'program')

    def test_wrong_identity_type_paths_and_malformed_items_rejected(self):
        for field, value in [('type', 'episode'), ('type', 'movie'), ('id', '634949'),
                             ('path', '/program/other_634949'), ('path', '/episode/other'),
                             ('watchPath', '/se/other_634949'), ('watchPath', '//evil.example/a'),
                             ('watchPath', '/se/foo?token=secret'), ('title', None)]:
            data = copy.deepcopy(self.data)
            data['item'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(cli.BackupError):
                cli.discover(URL, lambda p: data)
        for data in ({}, {'item': None}, {'item': []}):
            with self.assertRaises(cli.BackupError):
                cli.discover(URL, lambda p: data)

    def test_unobserved_numeric_alias_does_not_bind_by_suffix_or_custom_id(self):
        for alias in ('634949', '00852006480', 'wrong_634949'):
            with self.assertRaises(cli.BackupError):
                cli.discover('https://www.dr.dk/drtv/program/' + alias, lambda p: self.data)

    def test_standalone_filename_and_status_without_season_folder(self):
        ep = self.catalog()['episodes'][0]
        self.assertEqual(episode_stem(ep), ep['title'])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ep['title']
            folder.mkdir()
            (folder / (ep['title'] + '.mp4')).write_bytes(b'presence fixture, not media')
            self.assertEqual(scan_episode_status(tmp, [ep])[ep['id']], 'Findes · ikke verificeret')

    def test_shared_backup_folder_playlist_and_artwork(self):
        cat = self.catalog()
        ep = cat['episodes'][0]
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp) / ep['title'] / (ep['title'] + '.mp4')
            args = SimpleNamespace(command='backup', limit=0, output=tmp, state='unused', show_browser=False,
                                   ffmpeg_location=None, subtitle_mode='both', rate_limit=0,
                                   keep_going=False, pause_max=0)
            with patch.object(cli, 'BrowserPlayback') as browser, patch('media_backup.download_episode') as download, patch('artwork.save_artwork', return_value={}) as art:
                browser.return_value.__enter__.return_value.resolve.return_value = {'url': 'https://unused.invalid/master', 'drm': 'None'}
                download.return_value = {'status': 'downloaded', 'path': str(expected)}
                self.assertEqual(cli.run_media(args, cat), 0)
                self.assertEqual(download.call_args.args[2], expected.parent)
                art.assert_called_once_with(ep, str(expected), ffmpeg_location=None)
            playlist = (Path(tmp) / 'episodes.m3u8').read_text()
            self.assertIn('#EXTINF:-1,' + ep['title'] + '\n', playlist)
            self.assertNotIn('S00E00', playlist)
            self.assertEqual(json.loads((Path(tmp) / 'run-report.json').read_text())['episodes'][0]['content_type'], 'program')

    def test_malicious_input_never_fetches(self):
        for url in (URL + '?token=x', URL + '#x', URL + '/extra', URL.replace('www.dr.dk', 'evil.example'),
                    URL.replace('/program/', '/program/%2e%2e/')):
            fetch = Mock()
            with self.assertRaises(cli.BackupError):
                cli.discover(url, fetch)
            fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
