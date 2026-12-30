"""Offline metadata-only playback diagnosis; no credentials or network."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import drtv_backup as backup


EP = {'id': 'episode-1', 'title': 'Testepisode', 'watch_url': 'https://www.dr.dk/drtv/se/test_1'}
URL = 'https://api.drtv-platform.dr.dk/api/account/items/episode-1/videos'
SECRET = 'secret-token-never-copy'


def stream(**changes):
    value = {'accessService': 'StandardVideo', 'drm': 'None', 'format': 'video/hls',
             'url': 'https://media.invalid/master?' + SECRET,
             'headers': {'Authorization': SECRET}, 'subtitles': [{'url': SECRET}]}
    value.update(changes)
    return value


class DiagnosticTests(unittest.TestCase):
    def diagnostic(self, payload, status=200, authenticated=True, url=URL):
        return backup.playback_diagnostic(EP['id'], url, status, authenticated, payload)

    def test_whitelist_and_drm_states(self):
        cases = [('None', 'eligible', 'none'), (None, 'drm_unknown', 'null'),
                 (SECRET, 'drm_unknown', 'unknown'), ('Widevine', 'drm_protected', 'widevine'),
                 ('PlayReady', 'drm_protected', 'playready'), ('FairPlay', 'drm_protected', 'fairplay'),
                 ({'token': SECRET}, 'drm_unknown', 'unknown')]
        for drm, classification, state in cases:
            with self.subTest(drm=state):
                result = self.diagnostic([stream(drm=drm)])
                self.assertEqual(result['classification'], classification)
                self.assertEqual(result['streams'][0]['drm'], state)
                self.assertEqual(set(result), {'classification', 'summary', 'streams', 'http_status'})
                self.assertEqual(set(result['streams'][0]), {'format', 'drm', 'access_service'})
                self.assertNotIn(SECRET, json.dumps(result))
                self.assertNotIn('https:', json.dumps(result))
        row = stream()
        del row['drm']
        self.assertEqual(self.diagnostic([row])['streams'][0]['drm'], 'missing')
        self.assertEqual(self.diagnostic([row])['classification'], 'drm_unknown')

    def test_empty_malformed_and_other_formats(self):
        cases = [([], 'empty'), ({'error': SECRET}, 'invalid_response'),
                 ([None, 42, SECRET], 'invalid_response'),
                 ([stream(accessService=SECRET)], 'no_standard_stream'),
                 ([stream(format=SECRET)], 'unsupported_format')]
        for payload, expected in cases:
            with self.subTest(expected=expected):
                result = self.diagnostic(payload)
                self.assertEqual(result['classification'], expected)
                self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(self.diagnostic([None, stream()])['classification'], 'eligible')

    def test_access_denial_is_not_drm_and_source_checked_first(self):
        for status, auth in [(401, True), (403, True), (200, False)]:
            result = self.diagnostic([stream(drm='Widevine')], status, auth)
            self.assertEqual(result['classification'], 'access_blocked')
            self.assertEqual(result['streams'], [])
        for url in ['https://evil.invalid/videos?' + SECRET, URL.replace('episode-1', 'episode-2'),
                    URL.replace('https:', 'http:'), 'https://[broken']:
            with self.subTest(url=url), self.assertRaises(backup.BackupError) as caught:
                self.diagnostic([], 401, False, url)
            self.assertNotIn(SECRET, str(caught.exception))

    def test_malformed_stream_urls_fail_closed(self):
        for url in [None, {}, [], 17, 'https://[broken', 'http://media.invalid/master']:
            with self.subTest(value=type(url).__name__), self.assertRaises(backup.BackupError):
                backup.authorized_stream(EP['id'], URL, 200, True, [stream(url=url)])

    def test_authorization_remains_strict_with_safe_explanation(self):
        for row in [stream(drm=None), stream(drm=SECRET), stream(drm='Widevine'),
                    stream(format=SECRET), None, 42]:
            with self.subTest(row=type(row).__name__), self.assertRaises(backup.BackupError) as caught:
                backup.authorized_stream(EP['id'], URL, 200, True, [row])
            self.assertIn('Ingen udtrykkeligt DRM-fri standardstream', str(caught.exception))
            self.assertNotIn(SECRET, str(caught.exception))
        original = stream()
        self.assertIs(backup.authorized_stream(EP['id'], URL, 200, True, [None, original]), original)
        diagnostic = self.diagnostic([original])
        with self.assertRaises(backup.BackupError):
            backup.authorized_stream(EP['id'], URL, 200, True, diagnostic)


class BrowserDiagnosticTests(unittest.TestCase):
    def browser(self, payload, status=200, auth=True, url=URL):
        response = MagicMock()
        response.url = url
        response.status = status
        response.request.header_value.return_value = SECRET if auth else None
        response.json.return_value = payload
        browser = backup.BrowserPlayback('unused-state')
        browser.page = MagicMock()
        callbacks = {}
        browser.page.on.side_effect = lambda name, fn: callbacks.update({name: fn})
        browser.page.goto.side_effect = lambda *a, **k: callbacks['response'](response)
        return browser, response

    def test_browser_diagnostic_never_calls_authorizer(self):
        browser, response = self.browser([stream(drm='Widevine')])
        with patch.object(backup, 'authorized_stream', side_effect=AssertionError('no authorization')):
            result = browser.resolve(EP, diagnostic=True)
        self.assertEqual(result['classification'], 'drm_protected')
        self.assertNotIn(SECRET, json.dumps(result))
        browser.page.remove_listener.assert_called_once()
        response.request.header_value.assert_called_once_with('authorization')

    def test_access_denial_does_not_require_json_body(self):
        browser, response = self.browser(None, status=401)
        response.json.side_effect = ValueError(SECRET)
        result = browser.resolve(EP, diagnostic=True)
        self.assertEqual(result['classification'], 'access_blocked')
        self.assertEqual(result['http_status'], 401)
        response.json.assert_not_called()

    def test_default_resolution_still_uses_gate(self):
        browser, _ = self.browser([stream(drm='Widevine')])
        with self.assertRaises(backup.BackupError):
            browser.resolve(EP)
        browser, _ = self.browser([stream()])
        self.assertEqual(browser.resolve(EP), stream())


class DiagnosticCliTests(unittest.TestCase):
    def test_selected_cli_writes_safe_report_without_media(self):
        catalogue = {'episodes': [dict(EP, id='unselected'), EP]}
        diagnostic = backup.playback_diagnostic(EP['id'], URL, 200, True, [stream(drm='Widevine')])
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'diagnostic.json'
            with patch.object(backup, 'discover', return_value=catalogue), \
                    patch.object(backup, 'BrowserPlayback') as cls, \
                    patch.object(backup, 'run_media', side_effect=AssertionError('no media')) as media, \
                    patch.object(backup.logging, 'basicConfig'), \
                    patch.object(backup.logging, 'FileHandler'), self.assertLogs('drtv', level='INFO') as logs:
                cls.return_value.__enter__.return_value.resolve.return_value = diagnostic
                code = backup.main(['diagnose', '--episode-id', EP['id'], '--output', str(output)])
                cls.return_value.__enter__.return_value.resolve.assert_called_once_with(EP, diagnostic=True)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.read_text()), {'episodes': [dict(id=EP['id'], title=EP['title'], diagnostic=diagnostic)]})
            self.assertNotIn(SECRET, output.read_text() + '\n'.join(logs.output))
            media.assert_not_called()

    def test_retrieval_and_auth_errors_are_safe_and_nonzero(self):
        from argparse import Namespace
        for error in [backup.BackupError(SECRET), RuntimeError('https://secret.invalid/' + SECRET), None]:
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as temp:
                args = Namespace(episode_id=[EP['id']], limit=0, output=Path(temp) / 'report.json',
                                 state='unused', show_browser=False)
                with patch.object(backup, 'BrowserPlayback') as cls, self.assertLogs('drtv') as logs:
                    resolve = cls.return_value.__enter__.return_value.resolve
                    resolve.side_effect = error
                    resolve.return_value = backup.playback_diagnostic(EP['id'], URL, 401, False, None)
                    code = backup.run_diagnostics(args, {'episodes': [EP]})
                self.assertEqual(code, 1)
                text = args.output.read_text()
                self.assertNotIn(SECRET, text + '\n'.join(logs.output))
                self.assertEqual(len(json.loads(text)['episodes']), 1)

    def test_completed_metadata_reports_return_zero_even_when_blocked(self):
        from argparse import Namespace
        for payload in [[], {}, [None], [stream(drm=None)], [stream(format=SECRET)],
                        [stream(accessService=SECRET)], [stream()]]:
            with self.subTest(payload_type=type(payload).__name__), tempfile.TemporaryDirectory() as temp:
                args = Namespace(episode_id=[EP['id']], limit=0, output=Path(temp) / 'report.json',
                                 state='unused', show_browser=False)
                diagnostic = backup.playback_diagnostic(EP['id'], URL, 200, True, payload)
                with patch.object(backup, 'BrowserPlayback') as cls:
                    cls.return_value.__enter__.return_value.resolve.return_value = diagnostic
                    self.assertEqual(backup.run_diagnostics(args, {'episodes': [EP]}), 0)

    def test_session_and_catalogue_errors_do_not_echo_exception_text(self):
        from argparse import Namespace
        with tempfile.TemporaryDirectory() as temp:
            args = Namespace(episode_id=[EP['id']], limit=0, output=Path(temp) / 'report.json',
                             state='unused', show_browser=False)
            with patch.object(backup, 'BrowserPlayback') as cls, self.assertLogs('drtv') as logs:
                cls.return_value.__enter__.side_effect = OSError(SECRET)
                self.assertEqual(backup.run_diagnostics(args, {'episodes': [EP]}), 1)
            self.assertNotIn(SECRET, args.output.read_text() + '\n'.join(logs.output))
            with patch.object(backup, 'discover', side_effect=ValueError(SECRET)), \
                    patch.object(backup.logging, 'basicConfig'), patch.object(backup.logging, 'FileHandler'), \
                    self.assertLogs('drtv') as logs:
                self.assertEqual(backup.main(['diagnose', '--episode-id', EP['id']]), 1)
            self.assertNotIn(SECRET, '\n'.join(logs.output))

    def test_diagnose_requires_explicit_selection(self):
        with patch.object(backup, 'discover') as discover, patch('sys.stderr'), self.assertRaises(SystemExit) as caught:
            backup.main(['diagnose'])
        self.assertEqual(caught.exception.code, 2)
        discover.assert_not_called()


if __name__ == '__main__':
    unittest.main()
