"""Synthetic localhost evidence only; never contacts DRTV."""
import functools
import http.server
import importlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.requests = []
        requests = self.requests
        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, dict(self.headers)))
                super().do_GET()

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=self.tmp.name))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}/'

    def engine(self):
        spec = importlib.util.find_spec('media_backup')
        self.assertIsNotNone(spec, 'media engine must exist')
        return importlib.import_module('media_backup')

    def test_rejects_encrypted_child_manifest(self):
        m = self.engine()
        (self.root / 'master.m3u8').write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=200000\nchild.m3u8\n')
        (self.root / 'child.m3u8').write_text('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="secret.key"\n#EXTINF:2,\npart.ts\n#EXT-X-ENDLIST\n')
        with self.assertRaises(m.MediaBackupError):
            m.inspect_manifest(self.base + 'master.m3u8')

    def test_selects_highest_video_and_strict_danish_audio(self):
        m = self.engine()
        self.assertTrue(hasattr(m, 'select_formats'), 'format selector must exist')
        formats = [
            dict(format_id='v1', vcodec='h264', acodec='none', height=360),
            dict(format_id='v2', vcodec='h264', acodec='none', height=1080),
            dict(format_id='en', vcodec='none', acodec='aac', language='en'),
            dict(format_id='da', vcodec='none', acodec='aac', language='dan'),
        ]
        self.assertEqual([x['format_id'] for x in m.select_formats(formats, preferred_audio_language='da')], ['v2', 'da'])
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats[:3], allow_unknown_audio=True, preferred_audio_language='da')
        formats[-1].pop('language')
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats, preferred_audio_language='da')
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats, allow_unknown_audio=True, preferred_audio_language='da')
        self.assertEqual(len(m.select_formats([formats[1], formats[-1]], allow_unknown_audio=True, preferred_audio_language='da')), 2)
        formats[1]['has_drm'] = True
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats, preferred_audio_language='da')

    def make_hls(self):
        def ff(*args):
            subprocess.run(['ffmpeg', '-v', 'error', '-y', *args], cwd=self.root, check=True, capture_output=True)
        ff('-f', 'lavfi', '-i', 'testsrc2=size=128x96:rate=10', '-t', '2', '-c:v', 'libopenh264', '-g', '10', '-an', '-hls_time', '1', '-hls_list_size', '0', 'v.m3u8')
        ff('-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '2', '-c:a', 'aac', '-vn', '-hls_time', '1', '-hls_list_size', '0', 'a.m3u8')
        (self.root / 's.vtt').write_text('WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nSynthetic subtitle\n')
        (self.root / 's.m3u8').write_text('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\ns.vtt\n#EXT-X-ENDLIST\n')
        (self.root / 'master.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Dansk",LANGUAGE="da",DEFAULT=YES,AUTOSELECT=YES,URI="a.m3u8"\n#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Dansk",LANGUAGE="da",DEFAULT=YES,AUTOSELECT=YES,URI="s.m3u8"\n#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=128x96,CODECS="avc1.42c00a,mp4a.40.2",AUDIO="audio",SUBTITLES="subs"\nv.m3u8\n')

    def test_real_hls_download_metadata_subtitles_verification_skip(self):
        m = self.engine()
        self.assertTrue(hasattr(m, 'download_episode'), 'download engine must exist')
        self.make_hls()
        episode = dict(id='synthetic-episode', title='Synthetic episode', series='Synthetic series', season_number=1, episode_number=2, duration=2, webpage_url='https://invalid/?token=DO_NOT_STORE')
        result = m.download_episode(episode, self.base + 'master.m3u8?token=DO_NOT_STORE', self.root / 'out')
        path = Path(result['path'])
        self.assertTrue(path.is_file())
        self.assertEqual(result['status'], 'downloaded')
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)]))
        self.assertEqual({s['codec_type'] for s in probe['streams']}, {'video', 'audio', 'subtitle'})
        self.assertEqual(probe['format']['tags']['title'], episode['title'])
        self.assertEqual(probe['format']['tags']['show'], episode['series'])
        self.assertEqual(probe['format']['tags']['season_number'], '1')
        self.assertEqual(probe['format']['tags']['episode_sort'], '2')
        audio = next(s for s in probe['streams'] if s['codec_type'] == 'audio')
        self.assertEqual(audio.get('tags', {}).get('language'), 'dan')
        self.assertTrue(list(path.parent.glob('*.srt')))
        record = path.with_suffix('.verified.json')
        self.assertTrue(record.is_file())
        self.assertNotIn('DO_NOT_STORE', record.read_text())
        for artifact in path.parent.iterdir():
            if artifact.is_file():
                self.assertNotIn(b'DO_NOT_STORE', artifact.read_bytes())
        self.assertTrue(self.requests)
        for _, headers in self.requests:
            self.assertFalse({'authorization', 'cookie'} & {k.lower() for k in headers})
            self.assertNotIn('DO_NOT_STORE', str(headers))
        media_requests = len([p for p, _ in self.requests if p.endswith('.ts')])
        again = m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(len([p for p, _ in self.requests if p.endswith('.ts')]), media_requests)
        self.assertEqual(again['status'], 'skipped')
        self.assertEqual(again['path'], str(path))

    def test_missing_subtitle_prevents_verified_skip(self):

        m = self.engine()
        self.make_hls()
        episode = dict(id='missing-sub', title='Synthetic', duration=2)
        first = m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out')
        for path in (self.root / 'out').glob('*.srt'):
            path.unlink()
        second = m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(second['status'], 'downloaded')
        self.assertEqual(first['path'], second['path'])
        self.assertTrue(list((self.root / 'out').glob('*.srt')))

    def test_subtitle_modes_and_mode_change_are_verified(self):
        import inspect
        m = self.engine()
        self.assertIn('subtitle_mode', inspect.signature(m.download_episode).parameters)
        self.make_hls()
        ep = dict(id='subtitle-mode', duration=2)
        original_pixels = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(self.root / 'v.m3u8'),
                                                   '-map', '0:v:0', '-f', 'hash', '-'])
        for mode, embedded, sidecars in [('sidecar', 0, 1), ('embedded', 1, 0), ('both', 1, 1)]:
            with self.subTest(mode=mode):
                result = m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out', subtitle_mode=mode)
                self.assertEqual(result['status'], 'downloaded')
                path = Path(result['path'])
                probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)]))
                tracks = [s for s in probe['streams'] if s['codec_type'] == 'subtitle']
                self.assertEqual(len(tracks), embedded)
                self.assertEqual(len(list(path.parent.glob('*.srt'))), sidecars)
                pixels = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path),
                                                  '-map', '0:v:0', '-f', 'hash', '-'])
                self.assertEqual(pixels, original_pixels, 'Subtitles must not be burned into video')
                if embedded:
                    self.assertEqual(tracks[0]['codec_name'], 'mov_text')
                    text = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:s:0', '-f', 'srt', '-'])
                    self.assertIn(b'Synthetic subtitle', text)
                else:
                    self.assertIn('Synthetic subtitle', next(path.parent.glob('*.srt')).read_text())
                saved = json.loads(path.with_suffix('.verified.json').read_text())
                self.assertEqual(saved['subtitle_mode'], mode)
                again = m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out', subtitle_mode=mode)
                self.assertEqual(again['status'], 'skipped')

    def test_invalid_subtitle_mode_rejected_before_io(self):
        m = self.engine()
        import inspect
        self.assertIn('subtitle_mode', inspect.signature(m.download_episode).parameters)
        with self.assertRaises(m.MediaBackupError):
            m.download_episode({'id': 'bad-mode'}, self.base + 'missing', self.root / 'out', subtitle_mode='burnin')
        self.assertEqual(self.requests, [])

    def test_cli_passes_subtitle_mode_to_real_media_engine(self):
        import drtv_backup as cli
        from unittest.mock import patch
        self.make_hls()
        ep = dict(id='cli-subs', title='Synthetic', season_number=1, episode_number=1, duration=2)
        cat = dict(title='Synthetic', episodes=[ep])
        # Synthetic authorization seam only; all HTTP/media/remux is real localhost.
        with patch.object(cli, 'discover', return_value=cat), patch.object(cli, 'BrowserPlayback') as browser:
            browser.return_value.__enter__.return_value.resolve.return_value = {
                'url': self.base + 'master.m3u8', 'language': 'da', 'drm': 'None'}
            try:
                code = cli.main(['backup', '--subtitle-mode', 'sidecar', '--output', str(self.root / 'out'),
                                 '--log-file', str(self.root / 'cli.log')])
            except SystemExit as error:
                self.fail(f'CLI rejected subtitle option: {error}')
        self.assertEqual(code, 0)
        path = next((self.root / 'out').rglob('*.mp4'))
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)]))
        self.assertNotIn('subtitle', [s['codec_type'] for s in probe['streams']])
        self.assertTrue(list(path.parent.glob('*.srt')))

    def test_unknown_opt_in_does_not_authorize_later_strict_skip(self):
        m = self.engine()
        self.make_hls()
        master = self.root / 'master.m3u8'
        master.write_text(master.read_text().replace('LANGUAGE="da",', ''))
        episode = dict(id='unknown', title='Synthetic', duration=2)
        m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out', allow_unknown_audio=True, preferred_audio_language='da')
        with self.assertRaises(m.MediaBackupError):
            m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out', preferred_audio_language='da')

    def test_real_dash_download(self):
        m = self.engine()
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=128x96:rate=10', '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '2', '-c:v', 'libopenh264', '-g', '10', '-c:a', 'aac', '-metadata:s:a:0', 'language=dan', '-f', 'dash', str(self.root / 'clear.mpd')], check=True, capture_output=True)
        result = m.download_episode(dict(id='dash', duration=2), self.base + 'clear.mpd', self.root / 'out')
        self.assertEqual(result['status'], 'downloaded')
        self.assertTrue(m.verify_media(result['path'])['full_decode'])
        Path(result['path']).write_bytes(b'broken mp4')
        with self.assertRaises(m.MediaBackupError):
            m.verify_media(result['path'])

    def test_dash_protection_and_live_and_malformed_rejected(self):
        m = self.engine()
        for text in ['<MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period><AdaptationSet><ContentProtection schemeIdUri="urn:uuid:test"/></AdaptationSet></Period></MPD>', '<MPD type="dynamic"/>', '<html>not manifest</html>', '#EXTM3U\n#EXTINF:2,\npart.ts\n']:
            with self.subTest(text=text):
                (self.root / 'blocked').write_text(text)
                with self.assertRaises(m.MediaBackupError):
                    m.inspect_manifest(self.base + 'blocked')

    def test_missing_fragment_aborts_without_verification_record(self):
        m = self.engine()
        self.make_hls()
        segment = (self.root / 'v0.ts').read_bytes()
        (self.root / 'v0.ts').unlink()
        with self.assertRaises(m.MediaBackupError):
            m.download_episode(dict(id='missing-fragment'), self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(list((self.root / 'out').glob('*.verified.json')), [])
        self.assertTrue(list((self.root / 'out').rglob('*.part')))
        (self.root / 'v0.ts').write_bytes(segment)
        result = m.download_episode(dict(id='missing-fragment'), self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(result['status'], 'downloaded')

    def test_expected_duration_mismatch_cannot_mark_success(self):
        m = self.engine()
        self.make_hls()
        with self.assertRaises(m.MediaBackupError):
            m.download_episode(dict(id='duration', duration=100), self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(list((self.root / 'out').glob('*.verified.json')), [])
        result = m.download_episode(dict(id='duration', duration=2), self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(result['status'], 'downloaded')

    def test_full_decode_rejects_corruption_with_valid_container(self):
        m = self.engine()
        self.make_hls()
        result = m.download_episode(dict(id='decode'), self.base + 'master.m3u8', self.root / 'out')
        path = Path(result['path'])
        raw = bytearray(path.read_bytes())
        pos = raw.index(b'mdat')
        size = int.from_bytes(raw[pos - 4:pos], 'big')
        raw[pos + 4:pos - 4 + size] = b'\x00' * (size - 8)
        path.write_bytes(raw)
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'quiet', '-show_streams', '-show_format', '-of', 'json', str(path)]))
        self.assertIn('video', {s['codec_type'] for s in probe['streams']})
        self.assertGreater(float(probe['format']['duration']), 0)
        with self.assertRaises(m.MediaBackupError):
            m.verify_media(path)

    def test_completed_corrupt_source_does_not_poison_retries(self):
        m = self.engine()
        self.make_hls()
        with self.assertRaises(m.MediaBackupError):
            m.download_episode(dict(id='poisoned', duration=100), self.base + 'master.m3u8', self.root / 'out')
        source = next((self.root / 'out').rglob('source.mp4'))
        source.write_bytes(b'corrupt finished media')
        succeeded = None
        for attempt in range(2):
            try:
                succeeded = m.download_episode(dict(id='poisoned', duration=2), self.base + 'master.m3u8', self.root / 'out')
                break
            except m.MediaBackupError:
                pass
        self.assertIsNotNone(succeeded, 'A complete corrupted source poisoned every retry')
        self.assertEqual(succeeded['status'], 'downloaded')

    def test_api_track_identity_change_invalidates_skip(self):
        m = self.engine()
        self.make_hls()
        ep = dict(id='changed-api-track', duration=2)
        first = [{'language': 'DanishLanguageSubtitles', 'link': self.base + 's.vtt', 'format': 'text/vtt'}]
        second = [{'language': 'ForeignLanguageSubtitles', 'link': self.base + 's.vtt', 'format': 'text/vtt'}]
        m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out', api_subtitles=first)
        result = m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out', api_subtitles=second)
        self.assertEqual(result['status'], 'downloaded')

    def test_new_manifest_track_invalidates_skip(self):
        m = self.engine()
        self.make_hls()
        ep = dict(id='changed-manifest-track', duration=2)
        m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out')
        master = self.root / 'master.m3u8'
        text = master.read_text()
        line = next(x for x in text.splitlines() if 'TYPE=SUBTITLES' in x)
        master.write_text(text.replace(line, line + '\n' + line.replace('LANGUAGE="da"', 'LANGUAGE="en"').replace('NAME="Dansk"', 'NAME="English"')))
        result = m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(result['status'], 'downloaded')
        self.assertEqual(len(list((self.root / 'out').glob('*.srt'))), 2)

    def test_unknown_subtitle_format_cannot_be_silently_discarded(self):
        m = self.engine()
        from unittest.mock import patch
        self.make_hls()
        (self.root / 's.json').write_text('{}')
        original = m.yt_dlp.YoutubeDL.extract_info
        def extra_track(ydl, *args, **kwargs):
            info = original(ydl, *args, **kwargs)
            info.setdefault('subtitles', {})['zz'] = [{'ext': 'json', 'url': self.base + 's.json'}]
            return info
        with patch.object(m.yt_dlp.YoutubeDL, 'extract_info', extra_track):
            with self.assertRaises(m.MediaBackupError):
                m.download_episode(dict(id='unknown-sub-format'), self.base + 'master.m3u8', self.root / 'out')
        self.assertEqual(list((self.root / 'out').glob('*.verified.json')), [])

    def test_api_only_subtitles_are_preserved(self):
        m = self.engine()
        import inspect
        self.assertIn('api_subtitles', inspect.signature(m.download_episode).parameters)
        self.make_hls()
        master = self.root / 'master.m3u8'
        master.write_text('\n'.join(line for line in master.read_text().splitlines()
                                    if 'TYPE=SUBTITLES' not in line).replace(',SUBTITLES="subs"', '') + '\n')
        ep = dict(id='api-subtitles', duration=2)
        result = m.download_episode(ep, self.base + 'master.m3u8', self.root / 'out',
                    api_subtitles=[{'language': 'DanishLanguageSubtitles',
                                    'link': self.base + 's.vtt', 'format': 'text/vtt'}])
        self.assertTrue(list((self.root / 'out').glob('*.srt')))
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', result['path']]))
        self.assertIn('subtitle', {s['codec_type'] for s in probe['streams']})

    def test_api_language_override_is_single_language_only_and_recorded(self):
        m = self.engine()
        import inspect
        self.assertIn('trusted_api_audio_language', inspect.signature(m.download_episode).parameters)
        formats = [dict(format_id='v', vcodec='h264', acodec='none', height=1080), dict(format_id='a', vcodec='none', acodec='aac', language='en')]
        self.assertEqual(len(m.select_formats(formats, trusted_api_audio_language='da', preferred_audio_language='da')), 2)
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats + [dict(format_id='b', vcodec='none', acodec='aac', language='de')], trusted_api_audio_language='da', preferred_audio_language='da')
        with self.assertRaises(m.MediaBackupError):
            m.select_formats(formats, trusted_api_audio_language='en', preferred_audio_language='da')
        self.make_hls()
        master = self.root / 'master.m3u8'
        master.write_text(master.read_text().replace('LANGUAGE="da"', 'LANGUAGE="en"'))
        episode = dict(id='api-vouched', duration=2)
        result = m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out', trusted_api_audio_language='da', preferred_audio_language='da')
        saved = json.loads(Path(result['path']).with_suffix('.verified.json').read_text())
        self.assertEqual(saved['audio_language'], 'da')
        self.assertEqual(saved['audio_language_source'], 'trusted_api')
        self.assertEqual(saved['manifest_audio_languages'], ['en'])
        self.assertFalse(saved['auditory_language_verified'])
        again = m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out', trusted_api_audio_language='da', preferred_audio_language='da')
        self.assertEqual(again['status'], 'skipped')
        with self.assertRaises(m.MediaBackupError):
            m.download_episode(episode, self.base + 'master.m3u8', self.root / 'out', preferred_audio_language='da')


if __name__ == '__main__':
    unittest.main()
