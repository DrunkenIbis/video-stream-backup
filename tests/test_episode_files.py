import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import episode_files


class EpisodeStemTests(unittest.TestCase):
    def episode(self, **changes):
        value = dict(id='123', series='Paw Patrol', season_number=9, episode_number=3,
                     title='Paw Patrol: Catpack og Paw Patrol redder en rumudstilling')
        value.update(changes)
        return value

    def test_readable_without_duplicate_prefix(self):
        self.assertEqual(episode_files.episode_stem(self.episode()),
                         'Paw Patrol S09E03 Catpack og Paw Patrol redder en rumudstilling')

    def test_sanitized_unicode_and_dotted_title(self):
        result = episode_files.episode_stem(self.episode(title='Paw Patrol: Blå ø æ. / \\ : * ? " < > |\x00\x7f'))
        self.assertEqual(result, 'Paw Patrol S09E03 Blå ø æ')

    def test_utf8_limit_and_collision_resistant_truncation(self):
        first = episode_files.episode_stem(self.episode(title='ø' * 300))
        second = episode_files.episode_stem(self.episode(title='ø' * 300 + 'a'))
        third = episode_files.episode_stem(self.episode(title='ø' * 300, id='other'))
        self.assertLessEqual(len(first.encode()), 200)
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, third)
        self.assertEqual(first, episode_files.episode_stem(self.episode(title='ø' * 300)))

    def test_windows_reserved_device_prefix(self):
        self.assertEqual(episode_files.episode_stem(self.episode(series='CON.', title='Hej')),
                         'CON S09E03 Hej')
        self.assertEqual(episode_files.episode_stem(self.episode(series='CON.show', title='Hej')),
                         '_CON.show S09E03 Hej')

    def test_incomplete_metadata_preserves_uuid(self):
        expected = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:123'))
        for change in ({'series': None}, {'season_number': None}, {'episode_number': None},
                       {'season_number': 'invalid'}, {'episode_number': -1}):
            with self.subTest(change=change):
                self.assertEqual(episode_files.episode_stem(self.episode(**change)), expected)
        self.assertEqual(episode_files.episode_stem({'id': '123'}), expected)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.old = 'old-uuid'
        self.new = 'Paw Patrol S09E03 Mr. Blå'
        self.video = b'synthetic video fixture'
        self.sub = b'synthetic subtitle fixture'
        self.record = dict(sha256=hashlib.sha256(self.video).hexdigest(), size=len(self.video),
                           full_decode=True, sidecars={self.old + '.da.srt': hashlib.sha256(self.sub).hexdigest()})
        self.put(self.old + '.mp4', self.video)
        self.put(self.old + '.da.srt', self.sub)
        self.put(self.old + '.metadata.json', b'{"id":"123"}')
        self.save_record()

    def put(self, name, data):
        (self.root / name).write_bytes(data)

    def save_record(self):
        self.put(self.old + '.verified.json', json.dumps(self.record).encode())

    def migrate(self):
        return episode_files.migrate_legacy_files(self.root, self.old, self.new)

    def snapshot(self):
        return {p.name: (os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir() if not p.is_dir()}

    def test_migration_renames_only_recorded_files_and_preserves_partial(self):
        self.put(self.old + '.en.vtt', b'unrecorded')
        partial = self.root / ('.' + self.old + '.partial')
        partial.mkdir()
        (partial / 'source.mp4').write_bytes(b'partial')
        self.assertTrue(self.migrate())
        self.assertEqual((self.root / (self.new + '.mp4')).read_bytes(), self.video)
        self.assertEqual((self.root / (self.new + '.metadata.json')).read_bytes(), b'{"id":"123"}')
        result = json.loads((self.root / (self.new + '.verified.json')).read_text())
        self.assertEqual(result, dict(self.record, sidecars={self.new + '.da.srt': hashlib.sha256(self.sub).hexdigest()}))
        self.assertFalse((self.root / (self.old + '.mp4')).exists())
        self.assertFalse((self.root / (self.old + '.da.srt')).exists())
        self.assertEqual((self.root / (self.old + '.en.vtt')).read_bytes(), b'unrecorded')
        self.assertEqual((partial / 'source.mp4').read_bytes(), b'partial')
        self.assertFalse(self.migrate())

    def test_optional_metadata_and_missing_sidecars_map(self):
        (self.root / (self.old + '.metadata.json')).unlink()
        del self.record['sidecars']
        self.save_record()
        self.assertTrue(self.migrate())
        result = json.loads((self.root / (self.new + '.verified.json')).read_text())
        self.assertNotIn('sidecars', result)
        self.assertTrue((self.root / (self.old + '.da.srt')).exists())

    def test_failures_preflight_without_any_changes(self):
        cases = ['video_hash', 'video_size', 'subtitle_hash', 'missing_subtitle',
                 'traversal', 'foreign_sidecar', 'not_subtitle', 'invalid_record',
                 'missing_record', 'collision', 'dangling_destination', 'symlink_source',
                 'symlink_record', 'symlink_metadata', 'symlink_subtitle']
        for case in cases:
            with self.subTest(case=case):
                # Separate synthetic directories for each destructive setup.
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    for source in self.root.iterdir():
                        (root / source.name).write_bytes(source.read_bytes())
                    record = dict(self.record)
                    if case == 'video_hash':
                        (root / (self.old + '.mp4')).write_bytes(b'corrupt')
                    elif case == 'video_size':
                        record['size'] = 1
                    elif case == 'subtitle_hash':
                        (root / (self.old + '.da.srt')).write_bytes(b'changed')
                    elif case == 'missing_subtitle':
                        (root / (self.old + '.da.srt')).unlink()
                    elif case in ('traversal', 'foreign_sidecar', 'not_subtitle'):
                        name = {'traversal': '../outside.srt', 'foreign_sidecar': 'other.da.srt',
                                'not_subtitle': self.old + '.mp4'}[case]
                        record['sidecars'] = {name: hashlib.sha256(self.video).hexdigest()}
                    elif case == 'collision':
                        (root / (self.new + '.metadata.json')).write_bytes(b'existing')
                    elif case == 'dangling_destination':
                        (root / (self.new + '.da.srt')).symlink_to(root / 'missing')
                    (root / (self.old + '.verified.json')).write_text(json.dumps(record))
                    if case == 'invalid_record':
                        (root / (self.old + '.verified.json')).write_text('[]')
                    elif case == 'missing_record':
                        (root / (self.old + '.verified.json')).unlink()
                    elif case.startswith('symlink_'):
                        suffix = {'symlink_source': '.mp4', 'symlink_record': '.verified.json',
                                  'symlink_metadata': '.metadata.json', 'symlink_subtitle': '.da.srt'}[case]
                        path = root / (self.old + suffix)
                        path.unlink()
                        path.symlink_to(self.root / (self.old + suffix))
                    before = {p.name: os.readlink(p) if p.is_symlink() else p.read_bytes() for p in root.iterdir()}
                    with self.assertRaises(ValueError):
                        episode_files.migrate_legacy_files(root, self.old, self.new)
                    after = {p.name: os.readlink(p) if p.is_symlink() else p.read_bytes() for p in root.iterdir()}
                    self.assertEqual(before, after)

    def test_missing_root_is_missing_legacy(self):
        self.assertFalse(episode_files.migrate_legacy_files(self.root / 'absent', self.old, self.new))

    def test_link_failure_rolls_back_and_retry_succeeds(self):
        before = self.snapshot()
        real_link = os.link
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('synthetic disk failure')
            return real_link(*args, **kwargs)

        with patch('episode_files.os.link', side_effect=fail_second), self.assertRaises(ValueError):
            self.migrate()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.migrate())

    def test_process_interruption_preserves_old_set_and_refuses_collision(self):
        before = self.snapshot()
        real_link = os.link
        calls = 0

        def interrupt_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt()
            return real_link(*args, **kwargs)

        with patch('episode_files.os.link', side_effect=interrupt_second), self.assertRaises(KeyboardInterrupt):
            self.migrate()
        for name, value in before.items():
            self.assertEqual((self.root / name).read_bytes(), value)
        with self.assertRaises(ValueError):
            self.migrate()
        # Documented recovery: remove only the newly published duplicate link.
        duplicate = self.root / (self.new + '.mp4')
        self.assertTrue(os.path.samefile(duplicate, self.root / (self.old + '.mp4')))
        duplicate.unlink()
        self.assertTrue(self.migrate())

    def test_cleanup_interruption_leaves_complete_new_set(self):
        real_unlink = os.unlink

        def interrupt_cleanup(name, **kwargs):
            if name == self.old + '.metadata.json':
                raise KeyboardInterrupt()
            return real_unlink(name, **kwargs)

        with patch('episode_files.os.unlink', side_effect=interrupt_cleanup), self.assertRaises(KeyboardInterrupt):
            self.migrate()
        self.assertEqual((self.root / (self.new + '.mp4')).read_bytes(), self.video)
        saved = json.loads((self.root / (self.new + '.verified.json')).read_text())
        for name, digest in saved['sidecars'].items():
            self.assertEqual(hashlib.sha256((self.root / name).read_bytes()).hexdigest(), digest)
        self.assertFalse(self.migrate())

    def test_reject_unsafe_stems_and_symlink_root(self):
        before = self.snapshot()
        for stem in ('../escape', 'a/b', 'a\\b', '', '.', '..'):
            with self.subTest(stem=stem), self.assertRaises(ValueError):
                episode_files.migrate_legacy_files(self.root, self.old, stem)
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            episode_files.migrate_legacy_files(alias, self.old, self.new)
        alias.unlink()
        self.assertEqual(before, self.snapshot())


if __name__ == '__main__':
    unittest.main()
