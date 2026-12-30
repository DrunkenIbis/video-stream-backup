"""Standard subtitle output and honest absence reporting, with local media."""
import json
from pathlib import Path
import subprocess
import unittest
import os
import tempfile
import test_media_backup as fixtures


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class AbsenceWindowTests(unittest.TestCase):
    def test_completion_reports_no_offered_subtitles(self):
        import tkinter as tk
        from drtv_gui import App
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = App(root, workspace=Path(folder))
            try:
                app.action = 'backup'
                app.active_output = Path(folder)
                (Path(folder)/'run-report.json').write_text(json.dumps({'counts': {'downloaded': 1, 'skipped': 0, 'failed': 0},
                    'episodes': [{'subtitle_status': 'not_offered'}]}))
                app.completed()
                self.assertIn('uden tilbudte undertekster', app.status.get())
            finally:
                app.close()


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MediaTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.make_hls()

    def test_srt_matches_video_and_embedded_track_is_named(self):
        import media_backup as media
        f = self.fixture
        result = media.download_episode({'id': 'standard-subs', 'duration': 2}, f.base+'master.m3u8', f.root/'out')
        path = Path(result['path'])
        srt = path.with_suffix('.srt')
        self.assertTrue(srt.is_file(), 'First sidecar must match the video basename and be SRT')
        self.assertIn('00:00:00,000 --> 00:00:01,500', srt.read_text())
        self.assertIn('Synthetic subtitle', srt.read_text())
        probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(path)]))
        track = next(x for x in probe['streams'] if x['codec_type']=='subtitle')
        self.assertEqual(track['tags']['language'], 'dan')
        self.assertEqual(track['tags']['handler_name'], 'Dansk')
        self.assertEqual(result['subtitle_count'], 1)
        self.assertEqual(result['subtitle_status'], 'available')

    def test_api_webvtt_with_charset_parameter(self):
        import media_backup as media
        f = self.fixture
        result = media.download_episode({'id': 'mime-parameter', 'duration': 2},
            f.base+'master.m3u8', f.root/'out', api_subtitles=[{
                'language': 'CombinedLanguageSubtitles', 'format': 'text/vtt;charset=utf-8',
                'link': f.base+'s.vtt'}])
        self.assertEqual(result['subtitle_status'], 'available')
        self.assertTrue(Path(result['path']).with_suffix('.srt').is_file())

    def test_explicit_audio_label_keeps_original_provenance(self):
        import media_backup as media
        f = self.fixture
        master = f.root/'master.m3u8'
        master.write_text(master.read_text().replace('LANGUAGE="da"', 'LANGUAGE="en"'))
        ep = {'id': 'explicit-english-label', 'duration': 2}
        with self.assertRaises(media.MediaBackupError):
            media.download_episode(ep, f.base+'master.m3u8', f.root/'out', preferred_audio_language='da')
        result = media.download_episode(ep, f.base+'master.m3u8', f.root/'out', preferred_audio_language='en')
        saved = json.loads(Path(result['path']).with_suffix('.verified.json').read_text())
        self.assertEqual(saved['audio_language'], 'en')
        self.assertEqual(saved['audio_language_source'], 'manifest')
        again = media.download_episode(ep, f.base+'master.m3u8', f.root/'out', preferred_audio_language='en')
        self.assertEqual(again['status'], 'skipped')

    def test_existing_uuid_migrates_without_redownloading(self):
        import media_backup as media
        f = self.fixture
        ep = {'id': 'rename-existing', 'duration': 2}
        original = media.download_episode(ep, f.base+'master.m3u8', f.root/'out')
        old = Path(original['path'])
        ep.update(series='Paw Patrol', title='Paw Patrol: Catpack og Paw Patrol redder en rumudstilling',
                  season_number=9, episode_number=3)
        old.with_suffix('.metadata.json').write_text(json.dumps(ep))
        requests = len([p for p, _ in f.requests if p.endswith('.ts')])
        result = media.download_episode(ep, f.base+'master.m3u8', f.root/'out')
        path = Path(result['path'])
        self.assertEqual(path.name, 'Paw Patrol S09E03 Catpack og Paw Patrol redder en rumudstilling.mp4')
        self.assertEqual(result['status'], 'skipped')
        self.assertFalse(old.exists())
        self.assertTrue(path.with_suffix('.srt').is_file())
        self.assertTrue(path.with_suffix('.metadata.json').is_file())
        self.assertEqual(len([p for p, _ in f.requests if p.endswith('.ts')]), requests)
        renamed_episode = dict(ep, title='Paw Patrol: Ny titel')
        renamed = media.download_episode(renamed_episode, f.base+'master.m3u8', f.root/'out')
        self.assertEqual(renamed['status'], 'skipped')
        self.assertEqual(Path(renamed['path']).name, 'Paw Patrol S09E03 Ny titel.mp4')
        self.assertFalse(path.exists())
        path = Path(renamed['path'])
        before = path.read_bytes()
        with self.assertRaises(media.MediaBackupError):
            media.download_episode(dict(renamed_episode, id='different-episode'), f.base+'master.m3u8', f.root/'out')
        self.assertEqual(path.read_bytes(), before)

    def test_absence_is_explicit_not_a_json_subtitle(self):
        import media_backup as media
        f = self.fixture
        master = f.root/'master.m3u8'
        master.write_text('\n'.join(line for line in master.read_text().splitlines() if 'TYPE=SUBTITLES' not in line).replace(',SUBTITLES="subs"','')+'\n')
        ep = {'id': 'no-subtitles', 'duration': 2}
        result = media.download_episode(ep, f.base+'master.m3u8', f.root/'out')
        self.assertEqual(result.get('subtitle_status'), 'not_offered')
        self.assertEqual(result['subtitle_count'], 0)
        self.assertFalse(list((f.root/'out').glob('*.srt')))
        again = media.download_episode(ep, f.base+'master.m3u8', f.root/'out')
        self.assertEqual(again['status'], 'skipped')
        self.assertEqual(again['subtitle_status'], 'not_offered')

    def test_failed_mode_change_preserves_readable_identity_for_retry(self):
        import media_backup as media
        from unittest.mock import patch
        f = self.fixture
        ep = dict(id='retry-readable', title='Episode', series='Test', season_number=1, episode_number=1, duration=2)
        first = media.download_episode(ep, f.base+'master.m3u8', f.root/'out')
        original = media._run
        def fail_remux(command):
            if '-y' in command and str(command[-1]).endswith('complete.mp4'):
                raise media.MediaBackupError('Synthetic remux failure')
            return original(command)
        with patch.object(media, '_run', side_effect=fail_remux), self.assertRaises(media.MediaBackupError):
            media.download_episode(ep, f.base+'master.m3u8', f.root/'out', subtitle_mode='embedded')
        self.assertTrue(Path(first['path']).with_suffix('.verified.json').is_file())
        again = media.download_episode(ep, f.base+'master.m3u8', f.root/'out', subtitle_mode='embedded')
        self.assertEqual(again['status'], 'downloaded')
