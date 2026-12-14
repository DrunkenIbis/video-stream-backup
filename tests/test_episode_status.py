import tempfile
import unittest
from pathlib import Path


class EpisodeStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ep = {'id': 'episode-one', 'series': 'A show', 'season_number': 1,
                   'episode_number': 2, 'title': 'A title'}

    def status(self, root=None):
        from episode_status import scan_episode_status
        return scan_episode_status(self.root if root is None else root, [self.ep])[self.ep['id']]

    def folder(self):
        from drtv_backup import safe_component
        folder = self.root / safe_component(self.ep['series']) / 'Season 01'
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def video(self, stem=None, data=b'video'):
        from episode_files import episode_stem
        path = self.folder() / ((stem or episode_stem(self.ep)) + '.mp4')
        path.write_bytes(data)
        return path

    def test_file_presence_and_zero_length(self):
        path = self.video()
        self.assertEqual(self.status(), 'Findes · ikke verificeret')
        path.write_bytes(b'')
        self.assertEqual(self.status(), 'Ændret / ufuldstændig')

    def test_partial_uses_stable_uuid_not_title(self):
        import uuid
        legacy = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:' + self.ep['id']))
        (self.folder() / ('.' + legacy + '.partial')).mkdir()
        self.assertEqual(self.status(), 'Delvis download')

    def record(self, path, **changes):
        import json
        record = {'episode_id': self.ep['id'], 'size': path.stat().st_size,
                  'sha256': 'a' * 64, 'full_decode': True, 'sidecars': {}}
        record.update(changes)
        path.with_suffix('.verified.json').write_text(json.dumps(record))

    def test_record_requires_identity_size_and_sha256(self):
        path = self.video()
        self.record(path)
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')
        for change in ({'episode_id': 'other'}, {'sha256': 'bad'}, {'size': True}):
            with self.subTest(change=change):
                self.record(path, **change)
                self.assertEqual(self.status(), 'Findes · ikke verificeret')
        self.record(path, size=99)
        self.assertEqual(self.status(), 'Ændret / ufuldstændig')

    def test_metadata_can_establish_legacy_record_ownership(self):
        import json
        path = self.video()
        self.record(path, episode_id=None)
        path.with_suffix('.metadata.json').write_text(json.dumps({'id': self.ep['id']}))
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')

    def test_malformed_records_are_not_trusted(self):
        path = self.video()
        for payload in ('{bad', '[]', 'null', '42', '\ufffd'):
            path.with_suffix('.verified.json').write_text(payload)
            self.assertEqual(self.status(), 'Findes · ikke verificeret')

    def test_title_change_found_by_record_or_metadata(self):
        import json
        path = self.video('Older title')
        self.record(path)
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')
        path.with_suffix('.verified.json').unlink()
        path.with_suffix('.metadata.json').write_text(json.dumps({'id': self.ep['id']}))
        self.assertEqual(self.status(), 'Findes · ikke verificeret')

    def test_legacy_and_current_are_duplicates(self):
        import uuid
        legacy = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:' + self.ep['id']))
        self.record(self.video(legacy))
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')
        self.video()
        self.assertEqual(self.status(), 'Flere filer fundet')

    def test_unrelated_and_orphan_records_do_not_prove_presence(self):
        path = self.video('Different episode')
        self.record(path, episode_id='other')
        self.assertEqual(self.status(), 'Ikke hentet')
        self.record(path)
        path.unlink()
        self.assertEqual(self.status(), 'Ikke hentet')

    def test_output_root_isolation(self):
        self.record(self.video())
        other = self.root / 'other output'
        other.mkdir()
        self.assertEqual(self.status(other), 'Ikke hentet')
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')

    def test_missing_and_unsafe_sidecars_are_not_complete(self):
        path = self.video()
        for name in (path.stem + '.da.srt', '../../.private/secret', '/outside.srt'):
            with self.subTest(name=name):
                self.record(path, sidecars={name: 'b' * 64})
                self.assertEqual(self.status(), 'Sidefiler mangler / usikre')

    def test_symlinks_are_never_followed(self):
        path = self.video()
        self.record(path)
        link = self.root / 'linked-root'
        link.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.status(link), 'Mappe utilgængelig')
        record = path.with_suffix('.verified.json')
        saved = self.root / 'saved-record'
        record.rename(saved)
        record.symlink_to(saved)
        self.assertEqual(self.status(), 'Findes · ikke verificeret')
        path.unlink()
        path.symlink_to(saved)
        self.assertEqual(self.status(), 'Ikke hentet')

    def test_permission_denied_is_not_missing(self):
        from unittest.mock import patch
        with patch('episode_status.os.open', side_effect=PermissionError):
            self.assertEqual(self.status(), 'Mappe utilgængelig')

    def test_no_media_reads_writes_or_recursive_private_access(self):
        import os
        from unittest.mock import patch
        path = self.video()
        self.record(path)
        private = self.folder() / '.private'
        private.mkdir()
        (private / 'secret.mp4').write_bytes(b'secret')
        original = os.open
        def guarded(name, flags, *args, **kwargs):
            self.assertFalse(str(name).endswith('.mp4'))
            self.assertNotEqual(str(name), '.private')
            self.assertFalse(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
            return original(name, flags, *args, **kwargs)
        with patch('episode_status.os.open', side_effect=guarded):
            self.assertEqual(self.status(), 'Hentet · tidligere verificeret')

    def test_oversized_record_is_not_trusted(self):
        path = self.video()
        self.record(path, padding='x' * 262145)
        self.assertEqual(self.status(), 'Findes · ikke verificeret')

    def test_conflicting_metadata_never_confirms_ownership(self):
        import json
        path = self.video()
        self.record(path)
        path.with_suffix('.metadata.json').write_text(json.dumps({'id': 'other'}))
        self.assertEqual(self.status(), 'Findes · ikke verificeret')

    def test_symlinked_season_is_unavailable(self):
        folder = self.folder()
        target = self.root / 'elsewhere'
        folder.rename(target)
        folder.symlink_to(target, target_is_directory=True)
        self.assertEqual(self.status(), 'Mappe utilgængelig')

    def test_present_sidecar_and_sanitized_series(self):
        self.ep['series'] = 'Show / unsafe:name'
        path = self.video()
        subtitle = path.with_suffix('.da.srt')
        subtitle.write_text('subtitle')
        self.record(path, sidecars={subtitle.name: 'b' * 64})
        self.assertEqual(self.status(), 'Hentet · tidligere verificeret')

    def test_scan_budget_fails_closed(self):
        from unittest.mock import patch
        self.video()
        with patch('episode_status.MAX_SEASON_ENTRIES', 0):
            self.assertEqual(self.status(), 'Mappe utilgængelig')

    def test_existing_empty_root_is_not_downloaded(self):
        self.assertEqual(self.status(), 'Ikke hentet')

    def test_missing_or_non_directory_root_is_unavailable(self):
        self.assertEqual(self.status(self.root / 'absent'), 'Mappe utilgængelig')
        file = self.root / 'file'
        file.write_text('x')
        self.assertEqual(self.status(file), 'Mappe utilgængelig')
