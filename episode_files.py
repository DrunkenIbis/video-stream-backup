"""Readable episode names and conservative, offline legacy-file migration."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from contextlib import ExitStack
import unicodedata
import uuid


def _clean(value):
    value = unicodedata.normalize('NFC', value)
    value = ''.join(' ' if unicodedata.category(c).startswith('C') or c in '<>:"/\\|?*'
                    else c for c in value)
    return ' '.join(value.split()).strip(' .')


def episode_stem(episode):
    """Return a portable <=200 UTF-8 byte stem, or the legacy ID-based UUID.

    Truncated names carry a 12-hex SHA256 suffix bound to the full name and ID.
    Missing/invalid series or season/episode numbering retains legacy naming.
    """
    legacy = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:' + str(episode['id'])))
    series = episode.get('series')
    numbers = [episode.get('season_number'), episode.get('episode_number')]
    if episode.get('content_type') == 'program':
        title = episode.get('title')
        if not isinstance(title, str) or not _clean(title):
            return legacy
        stem = _clean(title)
    else:
        if not isinstance(series, str) or not _clean(series):
            return legacy
        if any(isinstance(n, bool) or not re.fullmatch(r'\d{1,6}', str(n)) for n in numbers):
            return legacy
        title = episode.get('title') or ''
        title = title if isinstance(title, str) else ''
        title = re.sub(r'^\s*' + re.escape(series.strip()) + r'\s*(?::|[-–—])\s*', '', title,
                       count=1, flags=re.IGNORECASE)
        if title.strip().casefold() == series.strip().casefold():
            title = ''
        stem = _clean(f'{_clean(series)} S{int(numbers[0]):02d}E{int(numbers[1]):02d} {_clean(title)}')
    if re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', stem.split('.', 1)[0].rstrip()):
        stem = '_' + stem
    if len(stem.encode('utf-8')) > 200:
        suffix = '-' + hashlib.sha256((stem + '\0' + str(episode['id'])).encode()).hexdigest()[:12]
        stem = stem.encode()[:200 - len(suffix)].decode('utf-8', errors='ignore').rstrip(' .') + suffix
    return stem


class EpisodeMigrationError(ValueError):
    """Migration refused or interrupted; message is safe for CLI display."""


def _basename(name):
    if (not isinstance(name, str) or not name or name in ('.', '..')
            or any(c in name for c in '/\\') or _clean(name) != name):
        raise EpisodeMigrationError('Unsafe migration filename')


def _open_root(root):
    # Walk with directory descriptors: even symlinked ancestor directories fail.
    path = Path(root).absolute()
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            if part == '..':
                raise EpisodeMigrationError('Unsafe migration directory')
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _identity(info):
    return info.st_dev, info.st_ino


def migrate_legacy_files(root, legacy_stem, new_stem):
    """Migrate verified legacy files without overwrites; return whether migrated.

    Linux/POSIX local filesystems supporting hard links and directory fsync are
    required. Missing legacy MP4 (or identical stems) returns False. An existing
    MP4 requires a valid verified record; metadata is optional. Only recorded,
    episode-prefixed subtitle files are migrated, with their SHA256 checked.
    Missing ``sidecars`` stays missing so the engine's compatibility rules remain
    intact. Paths containing symlinks are rejected, including root ancestors.

    Call with exclusive access to these episode files (no concurrent downloader
    or hostile writer). All names, source hashes and destinations are preflighted
    before writes. Hard links/O_EXCL never overwrite a destination. Ordinary
    publication failures roll back new names; originals remain until ALL new
    files are written and fsynced. Partial-work directories are never consulted.

    Crash limitation: this is not a multi-file atomic transaction. A process
    kill before publication completes can leave duplicate new names (or an
    incomplete new verified JSON), but the complete legacy set remains. A retry
    refuses these collisions: inspect and remove ONLY the new names, then retry.
    After publication completes, interrupted cleanup can leave legacy remnants;
    the complete new set is usable. Never silently redownload on migration error.
    """
    _basename(legacy_stem)
    _basename(new_stem)
    if legacy_stem == new_stem:
        return False
    try:
        with ExitStack() as stack:
            try:
                directory = _open_root(root)
            except FileNotFoundError:
                return False
            stack.callback(os.close, directory)

            def info(name):
                try:
                    return os.stat(name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    return None

            def source(name):
                before = info(name)
                if before is None or not stat.S_ISREG(before.st_mode):
                    raise EpisodeMigrationError('Missing or unsafe migration source')
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                stream = stack.enter_context(os.fdopen(fd, 'rb'))
                current = os.fstat(stream.fileno())
                if not stat.S_ISREG(current.st_mode) or _identity(before) != _identity(current):
                    raise EpisodeMigrationError('Migration source changed')
                return stream, current

            def check_hash(stream, digest):
                if not isinstance(digest, str) or not re.fullmatch('[0-9a-fA-F]{64}', digest):
                    raise EpisodeMigrationError('Invalid recorded SHA256')
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                if actual != digest.lower():
                    raise EpisodeMigrationError('Recorded SHA256 does not match migration source')

            old_video = legacy_stem + '.mp4'
            if info(old_video) is None:
                return False
            video, video_info = source(old_video)
            old_record = legacy_stem + '.verified.json'
            record_stream, record_info = source(old_record)
            record = json.load(record_stream)
            if not isinstance(record, dict):
                raise EpisodeMigrationError('Invalid verification record')
            check_hash(video, record.get('sha256'))
            if type(record.get('size')) is not int or record['size'] != video_info.st_size:
                raise EpisodeMigrationError('Recorded size does not match migration source')
            # List order makes MP4 the first old name removed after publication.
            entries = [(old_video, new_stem + '.mp4', video_info)]
            old_metadata = legacy_stem + '.metadata.json'
            if info(old_metadata) is not None:
                _, metadata_info = source(old_metadata)
                entries.append((old_metadata, new_stem + '.metadata.json', metadata_info))
            sidecars = record.get('sidecars', {})
            if not isinstance(sidecars, dict):
                raise EpisodeMigrationError('Invalid recorded subtitle files')
            renamed = {}
            for name, digest in sidecars.items():
                _basename(name)
                if (not name.startswith(legacy_stem + '.') or name.rsplit('.', 1)[-1].lower()
                        not in {'srt', 'vtt', 'ttml', 'dfxp', 'xml', 'ass', 'ssa', 'sbv',
                                'srv1', 'srv2', 'srv3', 'json3', 'lrc'}):
                    raise EpisodeMigrationError('Recorded subtitle is not owned by this episode')
                subtitle, subtitle_info = source(name)
                check_hash(subtitle, digest)
                new_name = new_stem + name[len(legacy_stem):]
                entries.append((name, new_name, subtitle_info))
                renamed[new_name] = digest
            if 'sidecars' in record:
                record['sidecars'] = renamed
            payload = (json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            new_record = new_stem + '.verified.json'
            destinations = [new for _, new, _ in entries] + [new_record]
            # Reserve metadata even when the legacy metadata is absent.
            destinations.append(new_stem + '.metadata.json')
            for name in destinations:
                _basename(name)
                if len(os.fsencode(name)) > os.fpathconf(directory, 'PC_NAME_MAX'):
                    raise EpisodeMigrationError('Migration filename exceeds filesystem limit')
                if info(name) is not None:
                    raise EpisodeMigrationError('Migration destination already exists')
            created = []
            published = False
            try:
                for old, new, expected in entries:
                    current = info(old)
                    if current is None or _identity(current) != _identity(expected):
                        raise EpisodeMigrationError('Migration source changed')
                    os.link(old, new, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    linked = info(new)
                    created.append((new, linked))
                    if not stat.S_ISREG(linked.st_mode) or _identity(linked) != _identity(expected):
                        raise EpisodeMigrationError('Migration source changed')
                fd = os.open(new_record, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
                created.append((new_record, os.fstat(fd)))
                with os.fdopen(fd, 'wb') as out:
                    out.write(payload)
                    out.flush()
                    os.fsync(out.fileno())
                os.fsync(directory)
                published = True
                for old, _, expected in entries + [(old_record, new_record, record_info)]:
                    current = info(old)
                    if current is None or _identity(current) != _identity(expected):
                        raise EpisodeMigrationError('Migration cleanup source changed; new files retained')
                    os.unlink(old, dir_fd=directory)
                os.fsync(directory)
                return True
            except Exception:
                if not published:
                    for name, expected in reversed(created):
                        current = info(name)
                        if current is not None and _identity(current) == _identity(expected):
                            os.unlink(name, dir_fd=directory)
                    os.fsync(directory)
                raise
    except EpisodeMigrationError:
        raise
    except (OSError, ValueError, UnicodeError, TypeError):
        raise EpisodeMigrationError('Legacy migration failed; inspect retained files before retrying') from None
