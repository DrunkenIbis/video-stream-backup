"""All-language policy; only generated local video and silence are used."""
import json
from pathlib import Path
import subprocess
import unittest
import media_backup as media
import test_media_backup as fixtures


class SelectionTests(unittest.TestCase):
    def test_best_per_language_role_and_unknown(self):
        formats = [dict(format_id='v', vcodec='h264', acodec='none', height=1080)]
        for name, lang, abr, role in [('da-low','da',64,''), ('da-high','da',128,''),
                                     ('en','en',128,''), ('ad','en',96,'description'),
                                     ('unknown',None,128,'')]:
            formats.append(dict(format_id=name, vcodec='none', acodec='aac', language=lang, abr=abr, role=role))
        self.assertEqual([f['format_id'] for f in media.select_formats(formats)],
                         ['v','da-high','en','ad','unknown'])
        self.assertEqual([f['format_id'] for f in media.select_formats(formats, preferred_audio_language='da')], ['v','da-high'])


class LocalAllAudioTests(unittest.TestCase):
    setUp = fixtures.MediaTests.setUp

    def make_multi(self):
        def ff(*args):
            subprocess.run(['ffmpeg','-v','error','-y',*args], cwd=self.root, check=True, capture_output=True)
        ff('-f','lavfi','-i','testsrc2=size=128x96:rate=10','-t','2','-c:v','libx264','-g','10','-an','-hls_time','1','-hls_list_size','0','v.m3u8')
        for name in ('da','en','unknown'):
            ff('-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','2','-c:a','aac','-vn','-hls_time','1','-hls_list_size','0',name+'.m3u8')
        self.master = self.root/'master.m3u8'
        self.inventory(['da','en'])
        self.ep = {'id':'multi','duration':2}

    def inventory(self, langs):
        lines = ['#EXTM3U']
        for lang in langs:
            label = '' if lang == 'unknown' else f'LANGUAGE="{lang}",'
            lines.append(f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="{lang}",{label}AUTOSELECT=YES,URI="{lang}.m3u8"')
        lines += ['#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=128x96,CODECS="avc1.42c00a,mp4a.40.2",AUDIO="audio"','v.m3u8']
        self.master.write_text('\n'.join(lines)+'\n')

    def download(self, **kwargs):
        return media.download_episode(self.ep, self.base+'master.m3u8', self.root/'out', **kwargs)

    def test_combined_video_audio_keeps_other_soundtracks(self):
        self.make_multi()
        subprocess.run(['ffmpeg','-v','error','-y','-i',str(self.root/'v.m3u8'),
                        '-i',str(self.root/'da.m3u8'),'-map','0:v','-map','1:a','-c','copy',
                        '-hls_time','1','-hls_list_size','0',str(self.root/'combined.m3u8')],check=True,capture_output=True)
        self.master.write_text('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="da",LANGUAGE="da",DEFAULT=YES\n'
                              '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="en",LANGUAGE="en",URI="en.m3u8"\n'
                              '#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=128x96,CODECS="avc1.42c00a,mp4a.40.2",AUDIO="audio"\ncombined.m3u8\n')
        result = self.download()
        self.assertEqual(result['audio_count'],2)
        self.assertIn('eng',result['audio_languages'])

    def test_same_language_description_role_is_named(self):
        self.make_multi()
        text = self.master.read_text()
        line = next(line for line in text.splitlines() if 'NAME="en"' in line)
        self.master.write_text(text.replace(line, line+'\n'+line.replace('NAME="en"','NAME="Audio description"')))
        result = self.download()
        probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',result['path']]))
        tracks = [s for s in probe['streams'] if s['codec_type']=='audio']
        self.assertEqual(len(tracks),3)
        self.assertIn('audio description',[s['tags'].get('handler_name') for s in tracks])

    def test_real_dash_all_languages(self):
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=128x96:rate=10',
                        '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','2',
                        '-map','0:v','-map','1:a','-map','1:a','-map','1:a',
                        '-c:v','libx264','-g','10','-c:a','aac',
                        '-metadata:s:a:0','language=dan','-metadata:s:a:1','language=eng',
                        '-metadata:s:a:2','language=und','-f','dash',str(self.root/'clear.mpd')],
                       check=True,capture_output=True)
        result = media.download_episode({'id':'dash-multi','duration':2},self.base+'clear.mpd',self.root/'out')
        self.assertEqual(result['audio_languages'],['dan','eng','und'])
        self.assertEqual(result['audio_count'],3)
        # DASH Role metadata must survive extraction even when both tracks use en.
        import xml.etree.ElementTree as ET
        manifest = self.root/'clear.mpd'
        tree = ET.parse(manifest)
        ns = '{urn:mpeg:dash:schema:mpd:2011}'
        audio_sets = [node for node in tree.iter(ns+'AdaptationSet') if node.get('contentType')=='audio']
        audio_sets[-1].set('lang','eng')
        ET.SubElement(audio_sets[-1], ns+'Role', {'schemeIdUri':'urn:mpeg:dash:role:2011','value':'description'})
        tree.write(manifest, encoding='unicode')
        changed = media.download_episode({'id':'dash-multi','duration':2},self.base+'clear.mpd',self.root/'out')
        self.assertEqual(changed['audio_count'],3)
        self.assertEqual(changed['audio_languages'],['dan','eng','eng'])

    def test_legacy_single_partial_and_record_cannot_hide_new_tracks(self):
        import uuid
        self.make_multi()
        first = self.download(preferred_audio_language='da')
        path = Path(first['path'])
        saved = json.loads(path.with_suffix('.verified.json').read_text())
        for key in ('audio_policy','audio_inventory','selected_video'):
            saved.pop(key)
        path.with_suffix('.verified.json').write_text(json.dumps(saved))
        parent = self.root/'out'/('.'+str(uuid.uuid5(uuid.NAMESPACE_URL,'media-backup:episode:multi'))+'.partial')
        parent.mkdir(exist_ok=True)
        (parent/'source.mp4').write_bytes(path.read_bytes())
        result = self.download()
        self.assertEqual(result['status'],'downloaded')
        self.assertEqual(result['audio_count'],2)
        self.assertTrue((parent/'source.mp4').exists(), 'Unproved legacy source must stay untouched')

    def test_full_decode_checks_second_audio(self):
        self.make_multi()
        result = self.download()
        path = Path(result['path'])
        packets = json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','a:1',
                '-show_packets','-of','json',str(path)]))['packets']
        raw = bytearray(path.read_bytes())
        for packet in packets:
            start, size = int(packet['pos']), int(packet['size'])
            raw[start:start+size] = b'\x00' * size
        path.write_bytes(raw)
        with self.assertRaises(media.MediaBackupError):
            media.verify_media(path)

    def test_real_all_tracks_skip_inventory_change_and_explicit(self):
        self.make_multi()
        first = self.download(trusted_api_audio_language='da')
        self.assertEqual(first.get('audio_count'),2)
        self.assertEqual(first['audio_languages'],['dan','eng'])
        requests = len([p for p,_ in self.requests if p.endswith('.ts')])
        again = self.download()
        self.assertEqual(again['status'],'skipped')
        self.assertEqual(again['audio_count'],2)
        self.assertEqual(len([p for p,_ in self.requests if p.endswith('.ts')]), requests)
        self.inventory(['da','en','unknown'])
        changed = self.download(trusted_api_audio_language='da')
        self.assertEqual(changed['status'],'downloaded')
        self.assertEqual(changed['audio_languages'],['dan','eng','und'])
        probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',changed['path']]))
        self.assertEqual([s['tags']['language'] for s in probe['streams'] if s['codec_type']=='audio'],['dan','eng','und'])
        self.assertEqual(media.verify_media(changed['path'])['audio_count'],3)
        with self.assertRaises(media.MediaBackupError):
            media.verify_media(changed['path'], expected_audio_languages=['dan'])
        explicit = self.download(preferred_audio_language='en')
        self.assertEqual(explicit['audio_languages'],['eng'])
        self.assertEqual(self.download(preferred_audio_language='en')['status'],'skipped')
        self.assertEqual(self.download()['audio_count'],3)
        saved = json.loads(Path(first['path']).with_suffix('.verified.json').read_text())
        self.assertEqual(saved['audio_policy'],'all')
        self.assertEqual(len(saved['audio_inventory']),3)
