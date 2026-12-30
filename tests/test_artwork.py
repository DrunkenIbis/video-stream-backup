"""Offline artwork fixtures; no broadcaster requests or existing media touched."""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import artwork

URL = 'https://shain-api.drtv-platform.dr.dk/public/image'
TOOLS = os.environ.get('ARTWORK_TEST_FFMPEG_LOCATION')
FFMPEG = str(Path(TOOLS) / 'ffmpeg') if TOOLS else shutil.which('ffmpeg')


class Response(io.BytesIO):
    status = 200

    def __init__(self, data, headers=None, url=URL):
        super().__init__(data)
        self.headers = headers or {}
        self.url = url

    def geturl(self):
        return self.url


class FixtureOpener:
    def __init__(self, data, headers=None):
        self.data, self.headers = data, headers
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return Response(self.data, self.headers)


@unittest.skipUnless(FFMPEG, 'FFmpeg needed for actual image decode fixtures')
class DecodedArtworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = {}
        ppm = b'P6\n16 12\n255\n' + b'\x11\x77\xbb' * (16 * 12)
        for fmt, codec in [('jpeg', 'mjpeg'), ('png', 'png'), ('webp', 'libwebp')]:
            cls.images[fmt] = subprocess.run(
                [FFMPEG, '-v', 'error', '-f', 'image2pipe', '-i', 'pipe:0',
                 '-frames:v', '1', '-threads', '1', '-c:v', codec,
                 '-f', 'image2pipe', 'pipe:1'], input=ppm, capture_output=True,
                check=True, timeout=15).stdout

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.video = Path(self.temp.name) / 'episode.mp4'
        self.video.write_bytes(b'unchanged user video')

    def save(self, data, **kwargs):
        self.opener = FixtureOpener(data)
        return artwork.save_artwork({'artwork': {'poster': URL}}, self.video,
                                    ffmpeg_location=TOOLS, opener=self.opener, **kwargs)

    def test_jpeg_saved_and_actually_decodable(self):
        result = self.save(self.images['jpeg'])
        poster = result['poster']
        self.assertEqual(poster['status'], 'downloaded')
        self.assertEqual((poster['width'], poster['height']), (16, 12))
        path = self.video.with_name('episode-poster.jpg')
        self.assertEqual(Path(poster['path']), path)
        self.assertEqual(result['fanart']['status'], 'not_offered')
        subprocess.run([FFMPEG, '-v', 'error', '-xerror', '-i', str(path),
                        '-frames:v', '1', '-f', 'null', '-'], check=True,
                       capture_output=True, timeout=15)
        self.assertEqual(self.video.read_bytes(), b'unchanged user video')
        request, timeout = self.opener.requests[0]
        self.assertEqual(request.get_method(), 'GET')
        self.assertFalse(request.has_header('Authorization'))
        self.assertFalse(request.has_header('Cookie'))
        self.assertGreater(timeout, 0)
        self.assertEqual(sorted(p.name for p in self.video.parent.iterdir()),
                         ['episode-poster.jpg', 'episode.mp4'])


    def test_png_and_webp_convert_to_jpeg(self):
        for fmt in ('png', 'webp'):
            with self.subTest(fmt=fmt):
                result = self.save(self.images[fmt])['poster']
                self.assertEqual(result['status'], 'downloaded')
                path = Path(result['path'])
                self.assertTrue(path.read_bytes().startswith(b'\xff\xd8\xff'))
                self.assertEqual((result['width'], result['height']), (16, 12))
                path.unlink()

    def test_existing_user_image_is_not_opened_or_replaced(self):
        path = self.video.with_name('episode-poster.jpg')
        path.write_bytes(b'user edited image retained exactly')
        before = path.stat()
        result = self.save(self.images['jpeg'])
        self.assertEqual(result['poster']['status'], 'existing')
        self.assertEqual(self.opener.requests, [])
        self.assertEqual(path.read_bytes(), b'user edited image retained exactly')
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)

    def test_symlink_and_directory_destinations_are_preserved(self):
        path = self.video.with_name('episode-poster.jpg')
        for target in (self.video, self.video.parent / 'nonexistent'):
            with self.subTest(target=target):
                path.symlink_to(target)
                self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'preserved')
                self.assertTrue(path.is_symlink())
                self.assertEqual(self.opener.requests, [])
                path.unlink()
        path.mkdir()
        self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'preserved')
        self.assertEqual(self.video.read_bytes(), b'unchanged user video')

    def test_parent_symlink_is_rejected(self):
        link = self.video.parent / 'linked'
        link.symlink_to(self.video.parent, target_is_directory=True)
        result = artwork.save_artwork({'artwork': {'poster': URL}}, link / 'episode.mp4',
                                     ffmpeg_location=TOOLS, opener=FixtureOpener(self.images['jpeg']))
        self.assertEqual(result['poster']['status'], 'failed')
        self.assertFalse(self.video.with_name('episode-poster.jpg').exists())

    def test_malformed_and_truncated_images_leave_no_partial_file(self):
        samples = [b'<html>not an image</html>', self.images['jpeg'][:-12],
                   self.images['png'][:-10], self.images['webp'][:-10],
                   b'\xff\xd8\xffbad image\xff\xd9']
        for data in samples:
            with self.subTest(data_length=len(data)):
                self.assertEqual(self.save(data)['poster']['status'], 'failed')
                self.assertEqual(list(self.video.parent.iterdir()), [self.video])

    def test_dimensions_and_byte_limits_fail_closed(self):
        with patch.object(artwork, 'MAX_DIMENSION', 10):
            self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'failed')
        with patch.object(artwork, 'MAX_PIXELS', 100):
            self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'failed')
        with patch.object(artwork, 'MAX_BYTES', 20):
            self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'failed')
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])

    def test_missing_tools_is_optional_failure(self):
        result = artwork.save_artwork({'artwork': {'poster': URL}}, self.video,
                                     ffmpeg_location=self.video.parent / 'absent',
                                     opener=FixtureOpener(self.images['jpeg']))
        self.assertEqual(result['poster']['status'], 'failed')
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])

    def test_decoder_timeout_is_optional_failure(self):
        with patch.object(artwork.subprocess, 'run', side_effect=subprocess.TimeoutExpired('tool', 20)):
            self.assertEqual(self.save(self.images['jpeg'])['poster']['status'], 'failed')
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])

    def test_fanart_independent_of_failed_poster(self):
        opener = FixtureOpener(self.images['png'])
        result = artwork.save_artwork({'artwork': {'poster': 'http://invalid/', 'fanart': URL}},
                                     self.video, ffmpeg_location=TOOLS, opener=opener)
        self.assertEqual(result['poster']['status'], 'failed')
        self.assertEqual(result['fanart']['status'], 'downloaded')
        self.assertEqual(Path(result['fanart']['path']).name, 'episode-fanart.jpg')
        self.assertEqual(len(opener.requests), 1)

    def test_atomic_publication_does_not_replace_racing_file(self):
        original_link = os.link
        def competing_link(source, destination):
            Path(destination).write_bytes(b'other writer')
            return original_link(source, destination)
        with patch.object(artwork.os, 'link', side_effect=competing_link):
            result = self.save(self.images['jpeg'])
        self.assertEqual(result['poster']['status'], 'existing')
        self.assertEqual(self.video.with_name('episode-poster.jpg').read_bytes(), b'other writer')
        self.assertEqual(len(list(self.video.parent.iterdir())), 2)

    def test_filesystem_without_hardlinks_fails_without_partial_file(self):
        with patch.object(artwork.os, 'link', side_effect=OSError('not supported')):
            result = self.save(self.images['jpeg'])
        self.assertEqual(result['poster']['status'], 'failed')
        self.assertEqual(list(self.video.parent.iterdir()), [self.video])


class ArtworkTests(unittest.TestCase):
    def test_untrusted_urls_are_rejected_before_open(self):
        opener = FixtureOpener(b'')
        for url in ('http://' + artwork.HOST + '/x', 'https://example.com/image',
                    'https://' + artwork.HOST + '.evil/image',
                    'https://user:secret@' + artwork.HOST + '/image',
                    'https://' + artwork.HOST + ':444/image',
                    'file:///image', 'https://' + artwork.HOST + '/x\n'):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    artwork._download(url, opener)
        self.assertEqual(opener.requests, [])

    def test_content_length_and_encoding_limits(self):
        for headers in ({'Content-Length': str(artwork.MAX_BYTES + 1)},
                        {'Content-Length': '-1'}, {'Content-Length': 'oops'},
                        {'Content-Length': '5'}, {'Content-Encoding': 'gzip'}):
            with self.subTest(headers=headers):
                with self.assertRaises(ValueError):
                    artwork._download(URL, FixtureOpener(b'abc', headers))

    def test_deadline_uses_single_reads_not_fill_buffer_reads(self):
        class SingleReadResponse(Response):
            def read(self, size=-1):
                raise AssertionError('read() may wait indefinitely while a peer trickles bytes')
            def read1(self, size=-1):
                return io.BytesIO.read(self, size)
        class SingleReadOpener:
            def open(self, request, timeout):
                return SingleReadResponse(b'abc')
        self.assertEqual(artwork._download(URL, SingleReadOpener()), b'abc')
        with patch.object(artwork.time, 'monotonic', side_effect=[0, artwork.DOWNLOAD_TIMEOUT + 1]):
            with self.assertRaises(TimeoutError):
                artwork._download(URL, SingleReadOpener())

    def test_network_failure_does_not_expose_source_url(self):
        with tempfile.TemporaryDirectory() as temp:
            opener = FixtureOpener(b'')
            opener.open = lambda *a, **k: (_ for _ in ()).throw(OSError(URL + '?secret=private'))
            result = artwork.save_artwork({'artwork': {'poster': URL}}, Path(temp) / 'x.mp4',
                                         opener=opener)
            self.assertEqual(result['poster']['status'], 'failed')
            self.assertNotIn('private', json.dumps(result))
            self.assertNotIn(artwork.HOST, json.dumps(result))

    def test_offhost_redirect_is_rejected_before_second_request(self):
        from email.message import Message
        from urllib.request import HTTPSHandler, build_opener
        from urllib.response import addinfourl
        calls, responses = [], []
        class FixtureHTTPS(HTTPSHandler):
            def https_open(self, request):
                calls.append(request.full_url)
                headers = Message()
                headers['Location'] = 'https://untrusted.invalid/private'
                response = addinfourl(io.BytesIO(), headers, request.full_url, 302)
                response.msg = 'Found'
                responses.append(response)
                return response
        opener = build_opener(FixtureHTTPS(), artwork._SafeRedirect())
        with self.assertRaises(ValueError):
            artwork._download(URL, opener)
        self.assertEqual(calls, [URL])
        self.addCleanup(responses[0].close)
        self.assertTrue(responses[0].closed)

    def test_same_host_redirect_is_allowed(self):
        from urllib.request import Request
        request = artwork._SafeRedirect().redirect_request(
            Request(URL), None, 302, 'Found', {}, URL + '/other')
        self.assertEqual(request.full_url, URL + '/other')

    def test_missing_artwork_is_not_offered(self):
        self.assertIsNotNone(importlib.util.find_spec('artwork'), 'artwork module is required')
        from artwork import save_artwork
        self.assertEqual(save_artwork({}, Path('unused.mp4')),
                         {'poster': {'status': 'not_offered'}, 'fanart': {'status': 'not_offered'}})


if __name__ == '__main__':
    unittest.main()
