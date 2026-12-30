"""Fail-closed media backup of caller-authorized, clear HLS/DASH URLs.

No browser cookies, Authorization headers, netrc, or login APIs are accepted.
The caller must supply a directly authorized manifest URL, not a webpage.
"""
import re
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import uuid

import yt_dlp
from yt_dlp.extractor.generic import GenericIE
from episode_files import episode_stem, migrate_legacy_files, EpisodeMigrationError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, ProxyHandler
import xml.etree.ElementTree as ET


class _AudioGenericIE(GenericIE):
    """Keep DASH roles distinct before yt-dlp merges equivalent period formats."""

    def __init__(self, downloader, audio_roles):
        super().__init__(downloader)
        self.audio_roles = audio_roles

    def _merge_mpd_periods(self, periods):
        def labelled_periods():
            for period in periods:
                for fmt in period['formats']:
                    if fmt.get('format_id') in self.audio_roles:
                        fmt['role'] = self.audio_roles[fmt['format_id']]
                yield period
        return super()._merge_mpd_periods(labelled_periods())


class _QuietLogger:
    def debug(self, message):
        pass

    info = warning = error = debug


def _run(command):
    try:
        return subprocess.run(command, check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        raise MediaBackupError('Media tool failed; no success record was written') from None


def _tools(location):
    if location:
        location = Path(location)
        folder = location if location.is_dir() else location.parent
        ffmpeg, ffprobe = str(folder / 'ffmpeg'), str(folder / 'ffprobe')
    else:
        ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        raise MediaBackupError('FFmpeg and FFprobe are required')
    return ffmpeg, ffprobe


def _hash(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def _iso_language(language):
    """Normalize declared ISO language labels; missing labels remain undetermined."""
    from yt_dlp.utils import ISO639Utils
    lang = (language or 'und').lower().split('-')[0]
    return ISO639Utils.short2long(lang) or (lang if re.fullmatch(r'[a-z]{3}', lang) else 'und')


def _audio_key(fmt):
    # Extractor role/name distinguishes commentary and audio description. Strip
    # bitrate-only differences, not names: multiple roles can share a language.
    role = fmt.get('role') or fmt.get('format_note') or ''
    role = re.sub(r'\b\d+(?:\.\d+)?\s*k(?:bps|b/s)?\b', '', str(role).lower()).strip(' ,-_')
    return (_iso_language(fmt.get('language')), role)


def verify_media(path, ffmpeg_location=None, expected_duration=None, *, expected_audio_languages=None, expected_audio_roles=None):
    """Probe required streams and finite duration, then decode all A/V fully."""
    ffmpeg, ffprobe = _tools(ffmpeg_location)
    probe = json.loads(_run([ffprobe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)]))
    types = {s['codec_type'] for s in probe.get('streams', [])}
    duration = float(probe.get('format', {}).get('duration', 0))
    if not {'video', 'audio'} <= types or not math.isfinite(duration) or duration <= 0:
        raise MediaBackupError('Verification requires video, audio and positive duration')
    if expected_duration is not None:
        expected = float(expected_duration)
        if not math.isfinite(expected) or expected <= 0 or abs(duration - expected) > max(2, expected * 0.02):
            raise MediaBackupError('Duration does not match expected episode length')
    _run([ffmpeg, '-v', 'error', '-xerror', '-err_detect', 'explode', '-i', str(path), '-map', '0:v', '-map', '0:a', '-f', 'null', '-'])
    audio_languages = [_iso_language(s.get('tags', {}).get('language'))
                       for s in probe['streams'] if s['codec_type'] == 'audio']
    if expected_audio_languages is not None and audio_languages != expected_audio_languages:
        raise MediaBackupError('Audio stream count or language inventory mismatch')
    audio_roles = [s.get('tags', {}).get('handler_name', '')
                   for s in probe['streams'] if s['codec_type'] == 'audio']
    if expected_audio_roles is not None and audio_roles != expected_audio_roles:
        raise MediaBackupError('Audio role labels mismatch')
    video = next(s for s in probe['streams'] if s['codec_type'] == 'video')
    return {'duration': duration, 'height': video.get('height'), 'width': video.get('width'),
            'sha256': _hash(Path(path)), 'size': Path(path).stat().st_size, 'full_decode': True,
            'audio_count': len(audio_languages), 'audio_languages': audio_languages}


def verify_subtitles(path, expected_count, ffmpeg_location=None):
    ffmpeg, ffprobe = _tools(ffmpeg_location)
    probe = json.loads(_run([ffprobe, '-v', 'error', '-show_streams', '-of', 'json', str(path)]))
    tracks = [s for s in probe.get('streams', []) if s.get('codec_type') == 'subtitle']
    if len(tracks) != expected_count or any(s.get('codec_name') != 'mov_text' for s in tracks):
        raise MediaBackupError('Embedded subtitle inventory mismatch')
    for index in range(expected_count):
        _run([ffmpeg, '-v', 'error', '-xerror', '-i', str(path), '-map', f'0:s:{index}', '-f', 'srt', '-'])


def download_episode(episode, stream_url, output_root, ffmpeg_location=None, *, allow_unknown_audio=False, trusted_api_audio_language=None, api_subtitles=None, subtitle_mode='both', rate_limit=0, preferred_audio_language='all', max_height=0):
    """Download an authorized clear VOD, preserving A/V bitstreams in MP4.

    Return status, absolute path, subtitle inventory status, audio_count and
    audio_languages (actual MP4 ISO-639-2 labels, including undetermined 'und').
    Default 'all' retains every offered language/role, one best rendition each.
    Explicit preferred_audio_language='da'/'en' selects one track instead.
    Readable final names; stable UUID5 staging permits resume after title changes.
    max_height=0 selects best; a positive cap selects only known source heights
    at or below it, never scaling. Skips require fresh dimensions and matching
    current selection; changing the cap alone can skip the same rendition.
    Staging is isolated by cap and format fingerprint under the UUID parent.
    Other policies' partials remain available for retry; successful policy work
    is removed. Legacy completed default sources resume after dimension checks;
    unidentifiable legacy fragments are retained but not reused.
    trusted_api_audio_language='da' (or 'dan') is a caller assertion from an
    authenticated API, not an auditory check. It may override a mislabeled
    manifest only in explicit Danish mode with one offered language; provenance is
    recorded and later skips require the same explicit trust assertion.
    Call serially for each episode/output directory (no concurrent-writer lock).
    Stable partial files permit yt-dlp resume. Never persist extraction JSON,
    URLs, browser cookies, descriptions, or download tool diagnostic output.
    """
    _validate_max_height(max_height)
    if isinstance(rate_limit, bool) or not isinstance(rate_limit, int) or rate_limit < 0:
        raise MediaBackupError('Rate limit must be a nonnegative integer (bytes/second)')
    if subtitle_mode not in ('embedded', 'sidecar', 'both'):
        raise MediaBackupError('Subtitle mode must be embedded, sidecar or both')
    if not episode.get('id'):
        raise MediaBackupError('Episode id is required')
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    legacy_stem = str(uuid.uuid5(uuid.NAMESPACE_URL, 'media-backup:episode:' + str(episode['id'])))
    stem = episode_stem(episode)
    final = root / (stem + '.mp4')
    record = final.with_suffix('.verified.json')
    try:
        migrated = migrate_legacy_files(root, legacy_stem, stem)
        if not final.exists():
            previous = set()
            for candidate in root.glob('*.verified.json'):
                try:
                    if not candidate.is_symlink() and json.loads(candidate.read_text()).get('episode_id') == episode['id']:
                        previous.add(candidate.name[:-len('.verified.json')])
                except (OSError, ValueError, AttributeError):
                    continue
            for candidate in root.glob('*.metadata.json'):
                try:
                    if not candidate.is_symlink() and json.loads(candidate.read_text()).get('id') == episode['id']:
                        previous.add(candidate.name[:-len('.metadata.json')])
                except (OSError, ValueError, AttributeError):
                    continue
            previous = {name for name in previous if (root / (name + '.mp4')).exists()}
            if len(previous) > 1:
                raise MediaBackupError('Multiple files claim this episode; refusing ambiguous rename')
            if previous:
                migrated = migrate_legacy_files(root, previous.pop(), stem)
        if final.exists() and stem != legacy_stem:
            saved_identity = json.loads(record.read_text()).get('episode_id')
            metadata = final.with_suffix('.metadata.json')
            if saved_identity is None and metadata.is_file():
                saved_identity = json.loads(metadata.read_text()).get('id')
            if not migrated and saved_identity != episode['id']:
                raise MediaBackupError('Filename collision: existing file belongs to an unverified/different episode')
    except (EpisodeMigrationError, OSError, ValueError):
        raise MediaBackupError('Safe filename migration failed; retained files must be checked before retry') from None
    ffmpeg, _ = _tools(ffmpeg_location)
    manifest_audio_roles = {}
    inspect_manifest(stream_url, audio_roles=manifest_audio_roles)
    work = root / ('.' + legacy_stem + '.partial')
    work.mkdir(exist_ok=True, mode=0o700)
    opts = {
        'logger': _QuietLogger(), 'quiet': True, 'no_warnings': True,
        'noprogress': True, 'geo_bypass': False, 'allow_unplayable_formats': False,
        'usenetrc': False, 'cookiefile': None, 'cookiesfrombrowser': None,
        'proxy': '', 'cachedir': False, 'writeinfojson': False,
        'continuedl': True, 'retries': 5, 'fragment_retries': 5,
        'ratelimit': rate_limit or None, 'concurrent_fragment_downloads': 1,
        'skip_unavailable_fragments': False, 'socket_timeout': 30,
        'hls_prefer_native': True, 'noplaylist': True,
        'allow_multiple_audio_streams': True, 'allow_multiple_video_streams': True,
        'writesubtitles': True, 'subtitleslangs': ['all'], 'subtitlesformat': 'best',
        'outtmpl': str(work / 'source.%(ext)s'), 'merge_output_format': 'mp4',
    }
    if ffmpeg_location:
        opts['ffmpeg_location'] = str(ffmpeg_location)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            extractor = _AudioGenericIE(ydl, manifest_audio_roles)
            ydl.add_info_extractor(extractor)
            info = ydl.extract_info(_url(stream_url), download=False, ie_key=extractor.ie_key())
            if not info or info.get('_type') in ('playlist', 'multi_video') or info.get('is_live'):
                raise MediaBackupError('Only a single finite media manifest is supported')
            selected = select_formats(info.get('formats', [info]), allow_unknown_audio, trusted_api_audio_language, preferred_audio_language, max_height)
            video = next(f for f in selected if f.get('vcodec') != 'none')
            audio_inventory = [{'language': _audio_key(f)[0], 'role': _audio_key(f)[1]}
                               for f in selected if f.get('acodec') != 'none']
            api_override = (preferred_audio_language in ('da', 'dan')
                            and trusted_api_audio_language in ('da', 'dan')
                            and not any(a['language'] == 'dan' for a in audio_inventory))
            expected_audio = ['dan' if api_override else a['language'] for a in audio_inventory]
            expected_roles = [a['role'] or expected_audio[i] for i, a in enumerate(audio_inventory)]
            selected_video = {key: video.get(key) for key in ('height', 'width', 'fps', 'tbr')}
            # Hash identifiers/resources, never persist URLs or extractor metadata.
            identity = [{key: f.get(key) for key in ('format_id', 'height', 'width', 'fps', 'tbr', 'vcodec', 'acodec', 'language')} for f in selected]
            selection_id = hashlib.sha256(json.dumps(
                [identity, preferred_audio_language, audio_inventory, expected_audio], sort_keys=True).encode()).hexdigest()
            selected_video['selection_id'] = selection_id
            partial_root = work
            work = partial_root / f'quality-{max_height}-{selection_id}'
            work.mkdir(exist_ok=True, mode=0o700)
            # Old default staging can resume only a completed source whose actual
            # dimensions match today's selection. Unknown legacy fragments stay put.
            legacy_source = partial_root / 'source.mp4'
            if not max_height and legacy_source.is_file() and not any(work.iterdir()):
                try:
                    proof = partial_root / 'source.audio.json'
                    source_proven = (proof.is_file() and json.loads(proof.read_text()) ==
                                     {'selection_id': selection_id, 'audio_inventory': audio_inventory})
                    legacy_probe = verify_media(legacy_source, ffmpeg_location,
                                                expected_audio_languages=None if source_proven else expected_audio)
                    if (legacy_probe['audio_count'] == len(expected_audio)
                            and video.get('height') and legacy_probe['height'] == video['height']
                            and (not video.get('width') or legacy_probe['width'] == video['width'])):
                        for old in partial_root.glob('source.*'):
                            if old.is_file():
                                old.replace(work / old.name)
                except (MediaBackupError, OSError, ValueError):
                    pass
            ydl.params['outtmpl']['default'] = str(work / 'source.%(ext)s')
            if api_subtitles:
                # Preserve API-only tracks as additional sidecars, rather than
                # overwriting manifest tracks with the same language.
                for index, sub in enumerate(api_subtitles):
                    lang = {'DanishLanguageSubtitles': 'da', 'ForeignLanguageSubtitles': 'da-foreign',
                            'CombinedLanguageSubtitles': 'da-combined'}.get(sub.get('language'), sub.get('language', 'und'))
                    if not re.fullmatch(r'[A-Za-z0-9_-]+', lang):
                        raise MediaBackupError('Unsupported subtitle language identifier')
                    media_type = str(sub.get('format', '')).split(';', 1)[0].strip().lower()
                    ext = {'text/vtt': 'vtt', 'vtt': 'vtt', 'webvtt': 'vtt',
                           'application/x-subrip': 'srt', 'srt': 'srt',
                           'application/ttml+xml': 'ttml', 'ttml': 'ttml'}.get(media_type)
                    if not ext:
                        raise MediaBackupError('Unsupported API subtitle format; no subtitle discarded')
                    info.setdefault('subtitles', {})[f'{lang}-api{index}'] = [
                        {'url': _url(sub.get('link', '')), 'ext': ext}]
            requested_subtitles = ydl.process_subtitles(stem, info.get('subtitles'), info.get('automatic_captions')) or {}
            if any(track.get('ext') not in ('vtt', 'srt', 'ass', 'ssa', 'ttml') for track in requested_subtitles.values()):
                raise MediaBackupError('Unsupported manifest subtitle format; no subtitle discarded')
            subtitle_inventory = []
            for language, track in sorted(requested_subtitles.items()):
                url = urlsplit(track.get('url', ''))
                # Store identity hashes, never signed URLs/tokens. Query expiry
                # changes do not cause duplicate media downloads.
                identity = hashlib.sha256((url.netloc + url.path).encode()).hexdigest()
                subtitle_inventory.append({'language': language, 'ext': track['ext'], 'resource': identity})
            old_sidecars = {}
            if final.exists() and record.exists():
                try:
                    saved = json.loads(record.read_text())
                    old_sidecars = saved.get('sidecars', {})
                    verified = verify_media(final, ffmpeg_location, episode.get('duration'),
                                            expected_audio_languages=expected_audio, expected_audio_roles=expected_roles)
                    language_ok = saved.get('audio_language') in (('da', 'dan') if preferred_audio_language in ('da', 'dan') else (preferred_audio_language,)) or (allow_unknown_audio and saved.get('audio_language') == 'unknown')
                    if preferred_audio_language == 'all':
                        language_ok = (saved.get('audio_policy') == 'all'
                                       and saved.get('audio_inventory') == audio_inventory)
                    if preferred_audio_language != 'all' and saved.get('audio_language_source') == 'trusted_api':
                        language_ok = trusted_api_audio_language in ('da', 'dan')
                    sidecars_ok = 'sidecars' in saved and all(
                        Path(name).name == name and _hash(root / name) == digest
                        for name, digest in saved.get('sidecars', {}).items())
                    # Safe migration only for a proved empty subtitle set.
                    inventory_ok = saved.get('subtitle_inventory') == subtitle_inventory
                    if 'subtitle_inventory' not in saved and not subtitle_inventory and saved.get('sidecars') == {}:
                        inventory_ok = True
                    mode_ok = saved.get('subtitle_mode', 'both') == subtitle_mode or not subtitle_inventory
                    delivery_ok = not subtitle_inventory or saved.get('subtitle_delivery_version') == 2
                    height = verified.get('height')
                    quality_ok = bool(height and (not max_height or height <= max_height)
                                      and (not video.get('height') or height == video['height'])
                                      and (not video.get('width') or verified.get('width') == video['width']))
                    if 'selected_video' in saved:
                        quality_ok = quality_ok and saved['selected_video'] == selected_video
                    else:
                        # Legacy records cannot prove unknown-height selection.
                        quality_ok = quality_ok and bool(video.get('height'))
                    if (quality_ok and saved.get('sha256') == verified['sha256'] and saved.get('full_decode')
                            and language_ok and sidecars_ok and inventory_ok and mode_ok and delivery_ok):
                        verify_subtitles(final, len(subtitle_inventory) if subtitle_mode != 'sidecar' else 0, ffmpeg_location)
                        if ('subtitle_inventory' not in saved or saved.get('episode_id') != episode['id']
                                or saved.get('max_height') != max_height or saved.get('selected_video') != selected_video):
                            saved['max_height'] = max_height
                            saved['selected_video'] = selected_video
                            saved['height'] = verified['height']
                            saved['width'] = verified['width']
                            saved['subtitle_inventory'] = subtitle_inventory
                            saved['episode_id'] = episode['id']
                            temp_record = work / 'verified.json'
                            temp_record.write_text(json.dumps(saved, indent=2) + '\n')
                            temp_record.replace(record)
                        if not any(work.iterdir()):
                            work.rmdir()
                        if not any(partial_root.iterdir()):
                            partial_root.rmdir()
                        return {'status': 'skipped', 'path': str(final), 'subtitle_count': len(subtitle_inventory),
                                'subtitle_status': 'available' if subtitle_inventory else 'not_offered',
                                'audio_count': verified['audio_count'], 'audio_languages': verified['audio_languages']}
                except (MediaBackupError, ValueError, OSError):
                    pass
            # Preserve ownership and the previous verified file across failed replacements.
            ydl.params['format'] = '+'.join(f['format_id'] for f in selected)
            ydl.format_selector = ydl.build_format_selector(ydl.params['format'])
            info.update(id=legacy_stem, title=legacy_stem)
            ydl.process_ie_result(info, download=True)
        sources = [p for p in work.glob('source.*') if p.suffix in ('.mp4', '.mkv', '.webm', '.ts') and p.name.count('.') == 1]
        if len(sources) != 1:
            raise MediaBackupError('Downloaded media output is ambiguous or missing')
        try:
            source_probe = verify_media(sources[0], ffmpeg_location)
            if source_probe['audio_count'] != len(expected_audio):
                raise MediaBackupError('Downloaded audio stream count does not match selected inventory')
        except MediaBackupError:
            sources[0].replace(work / ('rejected-' + sources[0].name + '.invalid'))
            raise
        (work / 'source.audio.json').write_text(json.dumps(
            {'selection_id': selection_id, 'audio_inventory': audio_inventory}))
        subtitles = sorted(p for p in work.glob('source.*') if p.suffix in ('.vtt', '.srt', '.ass', '.ssa', '.ttml'))
        if len(subtitles) != len(requested_subtitles):
            raise MediaBackupError('Subtitle download inventory mismatch; no success record written')
        # Normalize actual text to standard UTF-8 SRT; JSON records are never subtitles.
        normalized = []
        ordered_languages = sorted(requested_subtitles, key=lambda lang: (lang.split('-')[0] not in ('da', 'dan'), lang))
        for index, language in enumerate(ordered_languages):
            source = work / f'source.{language}.{requested_subtitles[language]["ext"]}'
            if source not in subtitles:
                raise MediaBackupError('Subtitle language/file mapping is ambiguous')
            target = work / f'normalized-{index}.srt'
            _run([ffmpeg, '-v', 'error', '-y', '-i', str(source), '-map', '0:s:0', '-c:s', 'srt', str(target)])
            normalized.append((language, target))
        subtitles = [path for _, path in normalized]
        pending = work / 'complete.mp4'
        embedded_subtitles = subtitles if subtitle_mode in ('embedded', 'both') else []
        cmd = [ffmpeg, '-v', 'error', '-y', '-i', str(sources[0])]
        for sub in embedded_subtitles:
            cmd += ['-i', str(sub)]
        cmd += ['-map', '0:v:0', '-map', '0:a']
        for index in range(len(embedded_subtitles)):
            cmd += ['-map', f'{index + 1}:0']
        cmd += ['-map_metadata', '-1', '-c:v', 'copy', '-c:a', 'copy', '-c:s', 'mov_text']
        for index in range(len(embedded_subtitles)):
            lang = normalized[index][0].split('-')[0]
            iso = {'da': 'dan', 'en': 'eng', 'sv': 'swe', 'no': 'nor', 'de': 'deu'}.get(lang, lang if len(lang) == 3 else 'und')
            label = 'Dansk' if iso == 'dan' else lang
            cmd += [f'-metadata:s:s:{index}', f'language={iso}',
                    f'-metadata:s:s:{index}', f'handler_name={label}',
                    f'-metadata:s:s:{index}', f'title={label}',
                    f'-disposition:s:{index}', 'default' if index == 0 else '0']
        for index, language in enumerate(expected_audio):
            cmd += [f'-metadata:s:a:{index}', f'language={language}',
                    f'-metadata:s:a:{index}', f'handler_name={expected_roles[index]}']
        for key, tag in [('title', 'title'), ('series', 'show'), ('season_number', 'season_number'), ('episode_number', 'episode_sort')]:
            if episode.get(key) is not None:
                value = str(episode[key])
                if '://' in value or re.search(r'(?i)(token|authorization|signature|cookie)\s*[=:]', value):
                    raise MediaBackupError('Sensitive URL/token content in episode metadata')
                cmd += ['-metadata', f'{tag}={value}']
        cmd += ['-movflags', '+faststart', str(pending)]
        try:
            _run(cmd)
            verified = verify_media(pending, ffmpeg_location, episode.get('duration'),
                                    expected_audio_languages=expected_audio, expected_audio_roles=expected_roles)
            if ((max_height and (not verified.get('height') or verified['height'] > max_height))
                    or (video.get('height') and verified.get('height') != video['height'])
                    or (video.get('width') and verified.get('width') != video['width'])):
                sources[0].replace(work / ('rejected-' + sources[0].name + '.invalid'))
                pending.unlink(missing_ok=True)
                raise MediaBackupError('Actual video dimensions do not match selected source quality')
            verify_subtitles(pending, len(embedded_subtitles), ffmpeg_location)
        except MediaBackupError:
            # Keep interrupted network fragments, but do not let an already
            # completed corrupt source make yt-dlp skip every recovery attempt.
            try:
                verify_media(sources[0], ffmpeg_location)
            except MediaBackupError:
                if sources[0].exists():
                    sources[0].replace(work / ('rejected-' + sources[0].name + '.invalid'))
                pending.unlink(missing_ok=True)
            raise
        verified['audio_language'] = next(((f.get('language') or 'unknown').lower() for f in selected if f.get('acodec') != 'none'), 'unknown')
        languages = {(f.get('language') or 'unknown').lower() for f in info.get('formats', [info]) if f.get('acodec') != 'none'}
        verified['manifest_audio_languages'] = sorted(language if re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]+)*|unknown', language) else 'unknown' for language in languages)
        verified['audio_language_source'] = 'manifest'
        verified['auditory_language_verified'] = False
        if preferred_audio_language != 'all' and verified['audio_language'] not in ('da', 'dan', preferred_audio_language):
            if trusted_api_audio_language and len(languages) == 1:
                verified['audio_language'] = 'da'
                verified['audio_language_source'] = 'trusted_api'
            else:
                verified['audio_language'] = 'unknown'
                verified['audio_language_source'] = 'unknown_opt_in'
        verified['audio_policy'] = preferred_audio_language
        verified['audio_inventory'] = audio_inventory
        verified['max_height'] = max_height
        verified['selected_video'] = selected_video
        verified['subtitle_inventory'] = subtitle_inventory
        verified['episode_id'] = episode['id']
        verified['subtitle_mode'] = subtitle_mode
        verified['subtitle_delivery_version'] = 2
        verified['api_subtitle_count'] = len(api_subtitles or [])
        verified['sidecars'] = {}
        for index, (language, sub) in enumerate(normalized if subtitle_mode in ('sidecar', 'both') else []):
            destination = root / (stem + ('' if index == 0 else '.' + language) + '.srt')
            shutil.copyfile(sub, destination)
            verified['sidecars'][destination.name] = _hash(destination)
        pending.replace(final)
        # Remove only unchanged, previously recorded files owned by this episode.
        # Never delete unrelated or user-edited subtitle files.
        for name, digest in old_sidecars.items():
            old = root / name
            if (name not in verified['sidecars'] and Path(name).name == name
                    and name.startswith(stem + '.') and old.is_file() and _hash(old) == digest):
                old.unlink()
        temp_record = work / 'verified.json'
        temp_record.write_text(json.dumps(verified, indent=2) + '\n')
        temp_record.replace(record)
        shutil.rmtree(work)
        if not any(partial_root.iterdir()):
            partial_root.rmdir()
        return {'status': 'downloaded', 'path': str(final), 'subtitle_count': len(subtitle_inventory),
                'subtitle_status': 'available' if subtitle_inventory else 'not_offered',
                'audio_count': verified['audio_count'], 'audio_languages': verified['audio_languages']}
    except MediaBackupError:
        raise
    except Exception:
        raise MediaBackupError('Download or remux failed; partial media retained for resume') from None


class MediaBackupError(RuntimeError):
    """Safe-to-display error: never includes remote URLs or tool stderr."""


def _validate_max_height(max_height):
    if isinstance(max_height, bool) or not isinstance(max_height, int) or max_height < 0:
        raise MediaBackupError('Maximum height must be a nonnegative integer; 0 means best')


def select_formats(formats, allow_unknown_audio=False, trusted_api_audio_language=None, preferred_audio_language='all', max_height=0):
    """Best video and best rendition of every language/role by default.

    Explicit ISO language selection retains the legacy single-track policy.
    API language vouching is ignored in all-language mode: never relabel tracks.
    """
    _validate_max_height(max_height)
    if trusted_api_audio_language not in (None, 'da', 'dan'):
        raise MediaBackupError('Trusted API language must be da or dan')
    if not re.fullmatch(r'[a-z]{2,3}', preferred_audio_language):
        raise MediaBackupError('Explicit audio language must be an ISO language code')
    if trusted_api_audio_language and preferred_audio_language not in ('all', 'da', 'dan'):
        raise MediaBackupError('Explicit audio selection conflicts with Danish API override')
    if any(f.get('has_drm') for f in formats):
        raise MediaBackupError('DRM formats are not supported')
    audio = [f for f in formats if f.get('acodec') != 'none']
    known = [f for f in audio if f.get('language') not in (None, '', 'und', 'unknown')]
    wanted = ('da', 'dan') if preferred_audio_language in ('da', 'dan') else (preferred_audio_language,)
    allowed = [f for f in known if f['language'].lower() in wanted]
    if not known and allow_unknown_audio:
        allowed = audio
    if not allowed and trusted_api_audio_language and len({(f.get('language') or 'unknown').lower() for f in audio}) == 1:
        allowed = audio
    if preferred_audio_language == 'all':
        allowed = audio
    if not allowed:
        raise MediaBackupError('Requested audio unavailable or language unknown')
    video = [f for f in formats if f.get('vcodec') != 'none' and (f.get('acodec') == 'none' or f in allowed)]
    if max_height:
        video = [f for f in video if isinstance(f.get('height'), (int, float))
                 and not isinstance(f['height'], bool) and 0 < f['height'] <= max_height]
    if not video:
        raise MediaBackupError('No video with known height within the requested cap' if max_height else 'Video unavailable')
    rank = lambda f: tuple(f.get(k) or 0 for k in ('height', 'width', 'fps', 'tbr', 'abr'))
    best = max(video, key=rank)
    if preferred_audio_language == 'all':
        groups = {}
        for fmt in allowed:
            groups.setdefault(_audio_key(fmt), []).append(fmt)
        selected = [best]
        included = _audio_key(best) if best.get('acodec') != 'none' else None
        for key, candidates in groups.items():
            if key == included:
                continue
            # Audio-only renditions avoid fetching duplicate video. Combined
            # renditions remain valid when they are the only source of a track.
            separate = [f for f in candidates if f.get('vcodec') == 'none']
            selected.append(max(separate or candidates, key=lambda f: tuple(f.get(k) or 0 for k in ('abr', 'asr', 'tbr'))))
        return selected
    if best.get('acodec') != 'none':
        return [best]
    separate = [f for f in allowed if f.get('vcodec') == 'none']
    if not separate:
        raise MediaBackupError('Compatible Danish audio unavailable')
    return [best, max(separate, key=rank)]


def _url(url):
    p = urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise MediaBackupError('Only HTTP(S) URLs without embedded credentials are accepted')
    return url


def inspect_manifest(url, _seen=None, *, audio_roles=None):
    """Inspect every HLS rendition (including audio/subtitles), or a DASH MPD.

    Reject all HLS encryption, even AES-128, live playlists, XML external
    references and DASH ContentProtection. Network failures are fail-closed.
    """
    seen = set() if _seen is None else _seen
    _url(url)
    if url in seen:
        return
    if len(seen) >= 128:
        raise MediaBackupError('Manifest nesting/count limit exceeded')
    seen.add(url)
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=30) as response:
            base = _url(response.url)
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise MediaBackupError('Manifest size limit exceeded')
        text = raw.decode('utf-8-sig')
        if text.lstrip().startswith('#EXTM3U'):
            children = []
            lines = text.splitlines()
            next_child = False
            for line in lines:
                line = line.strip()
                if line.startswith(('#EXT-X-KEY:', '#EXT-X-SESSION-KEY:')):
                    if not re.search(r'(?:^|:)METHOD=NONE(?:,|$)', line):
                        raise MediaBackupError('Encrypted HLS is not supported')
                if line.startswith(('#EXT-X-MEDIA:', '#EXT-X-I-FRAME-STREAM-INF:')):
                    children.extend(re.findall(r'URI="([^"]+)"', line))
                if line.startswith('#EXT-X-STREAM-INF:'):
                    next_child = True
                elif line and not line.startswith('#') and next_child:
                    children.append(line)
                    next_child = False
            if children:
                for child in children:
                    inspect_manifest(urljoin(base, child), seen)
            elif '#EXT-X-ENDLIST' not in text:
                raise MediaBackupError('Only finite VOD playlists are supported')
            return 'hls'
        if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
            raise MediaBackupError('External XML declarations are not supported')
        root = ET.fromstring(text)
        if root.tag.split('}')[-1] != 'MPD' or root.get('type', 'static') != 'static':
            raise MediaBackupError('Only static HLS/DASH manifests are supported')
        for node in root.iter():
            if node.tag.split('}')[-1] == 'ContentProtection':
                raise MediaBackupError('Protected DASH is not supported')
            if any(k.split('}')[-1] == 'href' for k in node.attrib):
                raise MediaBackupError('External DASH references are not supported')
        if audio_roles is not None:
            # yt-dlp currently omits DASH Role metadata. Bind it to exact
            # representation IDs, keeping distinct soundtracks of one language.
            for adaptation in root.iter():
                if adaptation.tag.split('}')[-1] != 'AdaptationSet':
                    continue
                for representation in adaptation:
                    if representation.tag.split('}')[-1] != 'Representation':
                        continue
                    roles = sorted({node.get('value', '') for parent in (adaptation, representation)
                                    for node in parent if node.tag.split('}')[-1] == 'Role'})
                    if roles and representation.get('id'):
                        role = ', '.join(roles)
                        if not re.fullmatch(r'[A-Za-z0-9 ,_-]{1,160}', role):
                            raise MediaBackupError('Unsupported DASH audio role label')
                        key = representation.get('id')
                        if key in audio_roles and audio_roles[key] != role:
                            raise MediaBackupError('Ambiguous DASH representation role')
                        audio_roles[key] = role
        return 'dash'
    except MediaBackupError:
        raise
    except Exception:
        raise MediaBackupError('Manifest inspection failed') from None
