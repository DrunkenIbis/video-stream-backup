"""Resolution policies: synthetic formats and localhost media only."""
import unittest
import media_backup as media
import json
from pathlib import Path
import subprocess
import uuid
from unittest.mock import patch
import test_media_backup as fixtures


class LocalQualityTests(unittest.TestCase):
    setUp = fixtures.MediaTests.setUp
    make_hls = fixtures.MediaTests.make_hls

    def variants(self):
        self.make_hls()
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc2=size=256x192:rate=10', '-t', '2', '-c:v', 'libopenh264',
                        '-g', '10', '-an', '-hls_time', '1', '-hls_list_size', '0', 'high.m3u8'],
                       cwd=self.root, check=True, capture_output=True)
        master = self.root / 'master.m3u8'
        master.write_text(master.read_text() + '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=256x192,CODECS="avc1.42c00a,mp4a.40.2",AUDIO="audio",SUBTITLES="subs"\nhigh.m3u8\n')
        self.ep = dict(id='quality', title='Quality', duration=2, season_number=1, episode_number=1)

    def download(self, cap=0, **kwargs):
        return media.download_episode(self.ep, self.base + 'master.m3u8', self.root / 'out', max_height=cap, **kwargs)

    def test_quality_change_skip_actual_height_and_no_upscale(self):
        self.variants()
        first = self.download(120)
        path = Path(first['path'])
        self.assertEqual(media.verify_media(path)['height'], 96)
        self.assertFalse([p for p, _ in self.requests if p.startswith('/high') and p.endswith('.ts')])
        original = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(self.root / 'v.m3u8'), '-map', '0:v:0', '-f', 'hash', '-'])
        result = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-f', 'hash', '-'])
        self.assertEqual(original, result)
        self.assertEqual(self.download(120)['status'], 'skipped')
        self.assertEqual(self.download()['status'], 'downloaded')
        self.assertEqual(media.verify_media(path)['height'], 192)
        self.assertEqual(self.download()['status'], 'skipped')
        self.assertEqual(self.download(120)['status'], 'downloaded')
        self.assertEqual(media.verify_media(path)['height'], 96)
        saved = json.loads(path.with_suffix('.verified.json').read_text())
        self.assertEqual(saved['max_height'], 120)
        self.assertEqual(saved['selected_video']['height'], 96)

    def test_none_eligible_before_media_bytes(self):
        self.variants()
        with self.assertRaises(media.MediaBackupError):
            self.download(80)
        self.assertFalse([p for p, _ in self.requests if p.endswith(('.ts', '.vtt'))])

    def test_changed_quality_does_not_reuse_completed_staging(self):
        self.variants()
        self.ep['duration'] = 100
        with self.assertRaises(media.MediaBackupError):
            self.download()
        old_source = next((self.root / 'out').rglob('source.mp4'))
        self.assertEqual(media.verify_media(old_source)['height'], 192)
        self.ep['duration'] = 2
        result = self.download(120)
        path = Path(result['path'])
        self.assertEqual(media.verify_media(path)['height'], 96)
        before = path.read_bytes()
        record = path.with_suffix('.verified.json').read_bytes()
        self.ep['duration'] = 100
        with self.assertRaises(media.MediaBackupError):
            self.download()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.with_suffix('.verified.json').read_bytes(), record)
        parent = self.root / 'out' / ('.' + str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:quality')) + '.partial')
        self.assertTrue(parent.is_dir())

    def test_false_manifest_dimensions_fail_closed_and_retry(self):
        self.variants()
        original = self.download()
        path = Path(original['path'])
        before = path.read_bytes()
        master = self.root / 'master.m3u8'
        correct = master.read_text()
        master.write_text(correct.replace('128x96', '128x80'))
        with self.assertRaisesRegex(media.MediaBackupError, 'Actual video dimensions'):
            self.download(80)
        self.assertEqual(path.read_bytes(), before)
        master.write_text(correct)
        self.assertEqual(self.download(120)['status'], 'downloaded')

    def test_unknown_height_rejected_without_segments(self):
        self.variants()
        master = self.root / 'master.m3u8'
        master.write_text(master.read_text().replace(',RESOLUTION=128x96', '').replace(',RESOLUTION=256x192', ''))
        with self.assertRaises(media.MediaBackupError):
            self.download(120)
        self.assertFalse([p for p, _ in self.requests if p.endswith('.ts')])

    def test_legacy_default_completed_source_can_resume(self):
        self.variants()
        self.ep['duration'] = 100
        with self.assertRaises(media.MediaBackupError):
            self.download()
        work = next((self.root / 'out').rglob('source.mp4')).parent
        for source in work.glob('source.*'):
            source.replace(work.parent / source.name)
        for other in work.iterdir():
            other.unlink()
        work.rmdir()
        requests = len([p for p, _ in self.requests if p.endswith('.ts')])
        self.ep['duration'] = 2
        result = self.download()
        self.assertEqual(result['status'], 'downloaded')
        self.assertEqual(len([p for p, _ in self.requests if p.endswith('.ts')]), requests)

    def test_cli_forwards_cap(self):
        import drtv_backup as cli
        self.variants()
        with patch.object(cli, 'discover', return_value=dict(title='Quality', episodes=[self.ep])), patch.object(cli, 'BrowserPlayback') as browser, patch.object(media, 'download_episode', wraps=media.download_episode) as download:
            browser.return_value.__enter__.return_value.resolve.return_value = {'url': self.base + 'master.m3u8', 'language': 'da'}
            code = cli.main(['backup', '--max-height', '480', '--output', str(self.root / 'out'), '--log-file', str(self.root / 'cli.log')])
        self.assertEqual(code, 0)
        self.assertEqual(download.call_args.kwargs['max_height'], 480)


class FormatQualityTests(unittest.TestCase):
    def test_best_available_below_cap_and_uncapped(self):
        formats = [dict(format_id=str(h), height=h, width=h * 2, vcodec='h264',
                        acodec='aac', language='da') for h in (360, 720, 1080, 2160)]
        for cap, expected in ((480, 360), (720, 720), (1080, 1080), (0, 2160)):
            with self.subTest(cap=cap):
                self.assertEqual(media.select_formats(formats, max_height=cap)[0]['height'], expected)
        unknown = dict(format_id='unknown', vcodec='h264', acodec='aac', language='da')
        for formats in ([unknown], [formats[-1]], [unknown, formats[-1]]):
            with self.assertRaises(media.MediaBackupError):
                media.select_formats(formats, max_height=1080)
        self.assertEqual(media.select_formats([unknown])[0], unknown)

    def test_invalid_cap_fails_before_io(self):
        for cap in (-1, True, 720.0, '720'):
            with self.subTest(cap=cap), self.assertRaises(media.MediaBackupError):
                media.download_episode({'id': 'invalid'}, 'https://invalid/', '/unused', max_height=cap)
