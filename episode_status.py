"""Bounded POSIX quick status for the selected output root.

Only expected series/season directories are enumerated, once per call. Videos
are stat'ed, never opened, hashed or decoded. At most 10,000 directory entries
per season and 256 KiB per adjacent JSON are accepted. Symlinked directories
(including root ancestors) are unavailable; symlinked files are ignored.

This is a best-effort filesystem snapshot, not an atomic downloader lock or a
network timeout. A blocked NAS syscall can block its worker. Matching sizes and
historical SHA256 records do not detect same-size changes or prove current
integrity. No history report, private directory or recorded external path is
consulted. An unmounted share whose mountpoint still exists cannot be identified
as offline from this API alone.
"""
import os
import json
import re
from pathlib import Path
import stat
import uuid

from drtv_backup import safe_component
from episode_files import episode_stem


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
MAX_SEASON_ENTRIES = 10000


def _open_directory(root):
    path = Path(root).absolute()
    fd = os.open(path.anchor, _DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            if part in ('..', '.private'):
                raise OSError('Unsafe directory')
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def scan_episode_status(root, episodes):
    """Return Danish quick-status labels keyed by string episode ID."""
    episodes = list(episodes)
    try:
        fd = _open_directory(root)
    except (OSError, ValueError):
        return {str(ep['id']): 'Mappe utilgængelig' for ep in episodes}
    result = {}
    inventories = {}
    try:
        for ep in episodes:
            try:
                series = episode_stem(ep) if ep.get('content_type') == 'program' else safe_component(ep['series'])
                if series == '.private':
                    raise OSError('Unsafe directory')
                series_fd = os.open(series, _DIR_FLAGS, dir_fd=fd)
                try:
                    season_fd = (os.dup(series_fd) if ep.get('content_type') == 'program' else
                                 os.open(f"Season {ep['season_number']:02d}", _DIR_FLAGS, dir_fd=series_fd))
                finally:
                    os.close(series_fd)
                try:
                    key = (series, ep.get('content_type'), ep['season_number'])
                    if key not in inventories:
                        inventories[key] = _inventory(season_fd)
                    result[str(ep['id'])] = _episode_status(season_fd, ep, inventories[key])
                finally:
                    os.close(season_fd)
            except FileNotFoundError:
                result[str(ep['id'])] = 'Ikke hentet'
            except (OSError, ValueError, TypeError, KeyError):
                result[str(ep['id'])] = 'Mappe utilgængelig'
    finally:
        os.close(fd)
    return result


def _info(fd, name):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _read_json(fd, name):
    info = _info(fd, name)
    if not info or not stat.S_ISREG(info.st_mode) or info.st_size > 262144:
        return {}
    try:
        opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(opened, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return {}
            data = stream.read(262145)
        if len(data) > 262144:
            return {}
        value = json.loads(data)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError, RecursionError):
        return {}


def _file_status(info, record, metadata, ep, fd, stem):
    if not info.st_size:
        return 'Ændret / ufuldstændig'
    owner = record.get('episode_id')
    if owner is None:
        owner = metadata.get('id')
    if (owner != ep['id'] or
            (metadata.get('id') is not None and metadata['id'] != ep['id'])):
        return 'Findes · ikke verificeret'
    size = record.get('size')
    if type(size) is int and size != info.st_size:
        return 'Ændret / ufuldstændig'
    digest = record.get('sha256')
    if type(size) is not int or not isinstance(digest, str) or not re.fullmatch('[a-fA-F0-9]{64}', digest):
        return 'Findes · ikke verificeret'
    sidecars = record.get('sidecars', {})
    if not isinstance(sidecars, dict):
        return 'Sidefiler mangler / usikre'
    for name in sidecars:
        if (not name.startswith(stem + '.') or '/' in name or '\\' in name
                or name.rsplit('.', 1)[-1].lower() not in
                {'srt', 'vtt', 'ttml', 'dfxp', 'xml', 'ass', 'ssa', 'sbv',
                 'srv1', 'srv2', 'srv3', 'json3', 'lrc'}):
            return 'Sidefiler mangler / usikre'
        sidecar = _info(fd, name)
        if not sidecar or not stat.S_ISREG(sidecar.st_mode) or not sidecar.st_size:
            return 'Sidefiler mangler / usikre'
    return 'Hentet · tidligere verificeret'


def _inventory(fd):
    videos = {}
    with os.scandir(fd) as entries:
        for count, entry in enumerate(entries):
            if count >= MAX_SEASON_ENTRIES:
                raise OSError('Season scan limit exceeded')
            name = entry.name
            if name.startswith('.') or not name.endswith('.mp4'):
                continue
            info = _info(fd, name)
            if info and stat.S_ISREG(info.st_mode):
                stem = name[:-4]
                videos[stem] = (info, _read_json(fd, stem + '.verified.json'),
                                _read_json(fd, stem + '.metadata.json'))
    return videos


def _episode_status(fd, ep, videos):
    legacy = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:' + str(ep['id'])))
    expected = {episode_stem(ep), legacy}
    matches = [(stem, data) for stem, data in videos.items()
               if stem in expected or data[1].get('episode_id') == ep['id']
               or data[2].get('id') == ep['id']]
    if len(matches) > 1:
        return 'Flere filer fundet'
    if matches:
        stem, data = matches[0]
        return _file_status(*data, ep, fd, stem)
    partial = _info(fd, '.' + legacy + '.partial')
    return 'Delvis download' if partial and stat.S_ISDIR(partial.st_mode) else 'Ikke hentet'
