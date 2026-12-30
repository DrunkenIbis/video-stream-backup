"""Public catalogue fixture only; no playback/media requests."""
import copy
import json
from pathlib import Path
import unittest
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import drtv_backup as cli

from drtv_backup import BackupError, discover

URL = 'https://www.dr.dk/drtv/episode/00853281380'
FIXTURE = Path(__file__).parent / 'fixtures' / 'single_episode.json'


class SingleEpisodeTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text())

    def test_numeric_episode_is_isolated_and_uses_supplied_uuid(self):
        fetch = Mock(return_value=self.data)
        result = discover(URL, fetch)
        fetch.assert_called_once_with('/episode/00853281380')
        self.assertTrue(result['complete'])
        self.assertEqual(len(result['episodes']), 1)
        ep = result['episodes'][0]
        self.assertEqual(ep['id'], '95dd315a-4729-4bf3-8158-5c276cb7716d')
        self.assertEqual((ep['season_number'], ep['episode_number']), (1, 1))
        self.assertEqual(ep['series'], 'Walter og Trofast')
        self.assertEqual(result['seasons'][0]['episode_count'], 1)

    def test_slug_episode_uses_actual_returned_path(self):
        self.data['item']['path'] = '/episode/walter-og-trofast_00853281380'
        result = discover('https://www.dr.dk/drtv' + self.data['item']['path'], lambda p: self.data)
        self.assertEqual(len(result['episodes']), 1)
        self.assertEqual(result['episodes'][0]['webpage_url'], 'https://www.dr.dk/drtv' + self.data['item']['path'])

    def test_slug_alias_can_resolve_to_supplied_numeric_identity(self):
        result = discover('https://www.dr.dk/drtv/episode/walter-og-trofast_00853281380', lambda p: self.data)
        self.assertEqual(result['episodes'][0]['id'], self.data['item']['id'])
        self.assertEqual(len(result['episodes']), 1)

    def test_alias_matches_supplied_custom_id(self):
        self.data['item']['path'] = '/episode/walter-og-trofast_00853281380'
        self.assertEqual(len(discover(URL, lambda p: self.data)['episodes']), 1)

    def test_unknown_wrong_type_and_malformed_items_stop(self):
        variants = [{}, {'item': None}, {'item': self.data['item']['season']}]
        for field, value in [('episodeNumber', None), ('id', '00853281380'), ('seasonId', 'wrong'), ('path', '/episode/other')]:
            data = copy.deepcopy(self.data)
            data['item'][field] = value
            if field == 'path':
                data['item'].pop('customId')
            variants.append(data)
        for data in variants:
            with self.subTest(data=data), self.assertRaises(BackupError):
                discover(URL, lambda p: data)

    def test_artwork_uses_observed_roles_with_provenance(self):
        ep = discover(URL, lambda p: self.data)['episodes'][0]
        images = self.data['item']['images']
        self.assertEqual(ep['artwork'], {'poster': images['poster'], 'fanart': images['wallpaper']})
        self.assertEqual(ep['metadata_artwork']['fanart'], {'source': 'episode', 'image_type': 'wallpaper'})

    def test_missing_episode_images_use_series_per_role(self):
        self.data['item']['images'].pop('poster')
        ep = discover(URL, lambda p: self.data)['episodes'][0]
        self.assertEqual(ep['artwork']['poster'], self.data['item']['season']['show']['images']['poster'])
        self.assertEqual(ep['metadata_artwork']['poster']['source'], 'series')
        self.assertEqual(ep['metadata_artwork']['fanart']['source'], 'episode')

    def test_same_supplied_image_can_serve_both_roles(self):
        self.data['item']['images']['wallpaper'] = self.data['item']['images']['poster']
        ep = discover(URL, lambda p: self.data)['episodes'][0]
        self.assertEqual(ep['artwork']['poster'], ep['artwork']['fanart'])

    def test_untrusted_or_token_image_urls_are_not_retained(self):
        original = self.data['item']['images']['poster']
        for bad in ['https://evil.example/cover.jpg', original + '&token=secret',
                    original.replace('https://', 'http://'),
                    original.replace('shain-api.', 'name:secret@shain-api.'),
                    original + '#secret']:
            data = copy.deepcopy(self.data)
            data['item']['images'] = {'poster': bad, 'wallpaper': bad}
            data['item']['season']['show']['images'] = {}
            ep = discover(URL, lambda p: data)['episodes'][0]
            self.assertEqual(ep['artwork'], {})
            self.assertNotIn('secret', json.dumps(ep))

    def test_malformed_links_do_not_fetch(self):
        for suffix in ['', '../serie/foo', 'foo?token=x', 'foo#x', 'foo/bar', 'foo%2fbar']:
            fetch = Mock()
            with self.subTest(suffix=suffix), self.assertRaises(BackupError):
                discover('https://www.dr.dk/drtv/episode/' + suffix, fetch)
            fetch.assert_not_called()


class ArtworkIntegrationTests(unittest.TestCase):
    def scenario(self, command='backup', status='downloaded', artwork_result=None):
        data = json.loads(FIXTURE.read_text())
        cat = discover(URL, lambda p: data)
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(command=command, limit=0, output=tmp, state='unused', show_browser=False,
                                   ffmpeg_location='/test/bin', subtitle_mode='both', rate_limit=0,
                                   keep_going=False, pause_max=0)
            done = {'status': status, 'path': str(Path(tmp) / 'episode.mp4')}
            art = artwork_result or {'poster': {'status': 'saved', 'path': str(Path(tmp) / 'episode-poster.jpg'), 'dimensions': [720, 1080]}}
            with patch.object(cli, 'BrowserPlayback') as browser, patch('media_backup.download_episode', return_value=done) as download, patch('media_backup.inspect_manifest', return_value='hls'), patch('artwork.save_artwork', return_value=art) as save:
                browser.return_value.__enter__.return_value.resolve.return_value = {'url': 'https://unused.invalid/master', 'drm': 'None', 'language': 'da'}
                code = cli.run_media(args, cat)
                report = json.loads((Path(tmp) / 'run-report.json').read_text())
            if command == 'probe':
                save.assert_not_called()
                download.assert_not_called()
            else:
                save.assert_called_once_with(cat['episodes'][0], done['path'], ffmpeg_location='/test/bin')
                self.assertEqual(report['episodes'][0]['artwork'], art)
            return code, report

    def test_artwork_after_fresh_download(self):
        code, report = self.scenario()
        self.assertEqual(code, 0)
        self.assertEqual(report['counts']['downloaded'], 1)

    def test_artwork_after_verified_skip(self):
        code, report = self.scenario(status='skipped')
        self.assertEqual(code, 0)
        self.assertEqual(report['counts']['skipped'], 1)

    def test_probe_never_saves_artwork(self):
        self.assertEqual(self.scenario(command='probe')[0], 0)

    def test_image_failure_warns_without_failing_video(self):
        with self.assertLogs(cli.LOG, level='WARNING'):
            code, report = self.scenario(artwork_result={'poster': {'status': 'failed', 'warning': 'Image unavailable'}})
        self.assertEqual(code, 0)
        self.assertEqual(report['episodes'][0]['status'], 'downloaded')
        self.assertEqual(report['counts']['failed'], 0)

    def test_diagnose_never_saves_artwork(self):
        cat = discover(URL, lambda p: json.loads(FIXTURE.read_text()))
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, 'BrowserPlayback') as browser, patch('artwork.save_artwork') as save:
            browser.return_value.__enter__.return_value.resolve.return_value = {'classification': 'empty', 'summary': 'Empty', 'streams': []}
            args = SimpleNamespace(episode_id=[cat['episodes'][0]['id']], limit=0, output=str(Path(tmp) / 'diag.json'), state='unused', show_browser=False)
            self.assertEqual(cli.run_diagnostics(args, cat), 0)
            save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
