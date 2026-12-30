#!/usr/bin/env python3
"""DRTV catalogue and authorized browser playback orchestration.

Never uses the legacy anonymous playback API or fabricates geography.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = 'https://api.drtv-platform.dr.dk/api'
DEFAULT_URL = 'https://www.dr.dk/drtv/serie/fantorangen-og-tallene_622115'
LOG = logging.getLogger('drtv')


class BackupError(RuntimeError):
    pass


def _check_playback_source(episode_id, response_url):
    try:
        p = urllib.parse.urlsplit(response_url)
        valid = (p.scheme == 'https' and p.netloc == 'api.drtv-platform.dr.dk'
                 and p.path == f'/api/account/items/{episode_id}/videos')
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise BackupError('Videosvar har forkert oprindelse eller episode-id.')


def _metadata_state(row, key, known):
    if key not in row:
        return 'missing'
    value = row[key]
    if value is None:
        return 'null'
    return known.get(value, 'unknown') if isinstance(value, str) else 'unknown'


def playback_diagnostic(episode_id, response_url, status, authenticated, payload):
    """Whitelist response metadata only. This report never authorizes media.

    Unknown DRM values are not proof of DRM or of its absence. In particular,
    JSON null and an absent DRM field are distinct from the explicit 'None'.
    """
    _check_playback_source(episode_id, response_url)
    result = {'classification': '', 'summary': '', 'streams': []}
    if type(status) is int and 100 <= status <= 599:
        result['http_status'] = status

    def finish(classification, summary):
        result.update(classification=classification, summary=summary)
        return result

    if status != 200 or not authenticated:
        return finish('access_blocked', 'Afspilningsadgang ikke godkendt; login/adgang skal kontrolleres. Dette er ikke dokumentation for DRM.')
    if not isinstance(payload, list):
        return finish('invalid_response', 'Ukendt videosvar; streammetadata kunne ikke vurderes.')
    if not payload:
        return finish('empty', 'Autentificeret HTTP 200, men videosvaret er tomt. Årsagen er ukendt; DRM er ikke påvist.')
    formats = {'video/hls': 'hls', 'application/dash+xml': 'dash', 'video/dash': 'dash'}
    drms = {'None': 'none', 'Widevine': 'widevine', 'PlayReady': 'playready', 'FairPlay': 'fairplay'}
    for row in payload:
        if not isinstance(row, dict):
            result['streams'].append(dict(format='invalid', drm='invalid', access_service='invalid'))
            continue
        result['streams'].append({
            'format': _metadata_state(row, 'format', formats),
            'drm': _metadata_state(row, 'drm', drms),
            'access_service': _metadata_state(row, 'accessService', {'StandardVideo': 'standard'}),
        })
    if not any(isinstance(row, dict) for row in payload):
        return finish('invalid_response', 'Videosvaret indeholder ingen gyldige streamposter.')
    standard = [row for row in result['streams'] if row['access_service'] == 'standard']
    if not standard:
        return finish('no_standard_stream', 'Ingen standardstream i videosvaret; andre eller ukendte adgangstyper godkendes ikke.')
    clear = [row for row in standard if row['drm'] == 'none']
    if any(row['format'] in ('hls', 'dash') for row in clear):
        return finish('eligible', 'Metadata angiver en udtrykkeligt DRM-fri standardstream i understøttet format. Diagnosen giver ikke downloadtilladelse; alle normale kontroller gælder fortsat.')
    if clear:
        return finish('unsupported_format', 'DRM-fri standardstream angivet, men formatet er ukendt eller ikke understøttet.')
    if any(row['drm'] in ('missing', 'null', 'unknown') for row in standard):
        return finish('drm_unknown', 'DRM-oplysningen mangler, er null eller ukendt for mindst én standardstream. DRM-frihed er ikke bekræftet; ukendte værdier kan indikere DRM, men er ikke sikkert bevis.')
    return finish('drm_protected', 'Standardstreams er udtrykkeligt markeret med kendt DRM (Widevine, PlayReady eller FairPlay). Beskyttelsen omgås ikke.')


def authorized_stream(episode_id, response_url, status, authenticated, payload):
    _check_playback_source(episode_id, response_url)
    if status != 200 or not authenticated:
        raise BackupError(f'Afspilningsadgang ikke godkendt (HTTP {status}); login/geoblokering omgås ikke.')
    if not isinstance(payload, list):
        raise BackupError('Ukendt videosvar fra DRTV.')
    eligible = [s for s in payload if isinstance(s, dict) and s.get('accessService') == 'StandardVideo'
                and s.get('drm') == 'None' and s.get('format') in ('video/hls', 'application/dash+xml', 'video/dash')]
    if not eligible:
        diagnostic = playback_diagnostic(episode_id, response_url, status, authenticated, payload)
        raise BackupError('Ingen udtrykkeligt DRM-fri standardstream; stopper. ' + diagnostic['summary'])
    # The current API normally offers one standard HLS master with all qualities.
    # Do not silently choose between independent masters with unknown quality.
    hls = [s for s in eligible if s.get('format') == 'video/hls']
    choices = hls or eligible
    if len(choices) != 1:
        raise BackupError('Flere standardmasters: kvalitetsvalg kræver ny inspektion.')
    stream = choices[0]
    url = stream.get('url')
    try:
        https = isinstance(url, str) and urllib.parse.urlsplit(url).scheme == 'https'
    except ValueError:
        https = False
    if not https:
        raise BackupError('Stream skal bruge HTTPS.')
    return stream


def catalog_path(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme != 'https' or p.netloc not in ('www.dr.dk', 'dr.dk') or p.query or p.fragment:
        raise BackupError('Brug en ren https://www.dr.dk/drtv/ URL til serie, sæson eller episode.')
    if not re.fullmatch(r'/drtv/(serie|saeson|episode|program)/[\w-]+', p.path):
        raise BackupError('URL skal pege på en DRTV-serie, sæson eller episode.')
    return p.path.removeprefix('/drtv')


def get_page(path):
    if not re.fullmatch(r'/(serie|saeson|episode|program)/[\w-]+', path):
        raise BackupError('Ukendt katalogsti; stopper i stedet for at gætte.')
    query = urllib.parse.urlencode(dict(device='web_browser', lang='da', sub='Anonymous2',
                                       item_detail_expand='all', path=path))
    url = API + '/page?' + query
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise BackupError(f'Katalog HTTP {exc.code}; adgangskrav omgås ikke.') from None
            delay = min(60, int(exc.headers.get('Retry-After', '0')) if exc.headers.get('Retry-After', '').isdigit() else 0)
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise BackupError('Katalognetværk fejlede efter fire forsøg.') from None
            delay = 0
        time.sleep(max(delay, 2 ** attempt))


def complete_items(collection, label):
    if not isinstance(collection, dict) or not isinstance(collection.get('items'), list):
        raise BackupError(f'{label}: ukendt listeformat.')
    rows = collection['items']
    ids = [r.get('id') for r in rows]
    if not all(ids) or len(set(ids)) != len(ids):
        raise BackupError(f'{label}: manglende eller duplikerede id’er.')
    if not isinstance(collection.get('size'), int) or len(rows) != collection['size']:
        raise BackupError(f'{label}: ufuldstændig liste/paginering; ingen delvis backup igangsat.')
    return rows


def public_image_url(value):
    """Accept only the observed public provider resize endpoint and parameters."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value):
        return None
    try:
        parsed = urllib.parse.urlsplit(value)
        if (parsed.scheme != 'https' or parsed.netloc != 'shain-api.drtv-platform.dr.dk'
                or parsed.path != '/v1/dataservice/ResizeImage/$value' or parsed.fragment):
            return None
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        query = dict(pairs)
        if len(query) != len(pairs):
            return None
        patterns = {
            'ResizeAction': r"'fill'", 'HorizontalAlignment': r"'center'",
            'VerticalAlignment': r"'top'", 'Source': r'0',
            'ImageId': r"'[A-Za-z0-9-]{1,80}'",
            'entityId': r"'[0-9a-fA-F-]{36}'", 'entityType': r"'Item'",
            'Width': r'[1-9][0-9]{0,3}', 'Height': r'[1-9][0-9]{0,3}',
        }
        if set(query) != set(patterns) or any(not re.fullmatch(patterns[k], v) for k, v in query.items()):
            return None
    except (ValueError, TypeError):
        return None
    return value


def catalog_artwork(ep, show):
    artwork, provenance = {}, {}
    for role, image_type in (('poster', 'poster'), ('fanart', 'wallpaper')):
        for source, row in (('episode', ep), ('series', show)):
            images = row.get('images')
            value = public_image_url(images.get(image_type)) if isinstance(images, dict) else None
            if value:
                artwork[role] = value
                provenance[role] = {'source': source, 'image_type': image_type}
                break
    return artwork, provenance


def episode_metadata(ep, show, number):
    artwork, provenance = catalog_artwork(ep, show)
    return {
        'artwork': artwork, 'metadata_artwork': provenance,
        'id': ep['id'], 'title': ep['title'], 'series': show['title'],
        'season_number': number, 'episode_number': ep['episodeNumber'],
        'duration': ep.get('duration'), 'description': ep.get('shortDescription', ''),
        'webpage_url': 'https://www.dr.dk/drtv' + ep['path'],
        'watch_url': 'https://www.dr.dk/drtv' + ep.get('watchPath', ep['path']),
        'geo_restricted': ep.get('customFields', {}).get('IsGeoRestricted'),
        'available_from': ep.get('customFields', {}).get('AvailableFrom'),
    }


def single_episode_catalog(url, path, item):
    """Use only the requested item; never expand its related season list."""
    if not isinstance(item, dict) or item.get('type') != 'episode':
        raise BackupError('Kataloget indeholder ikke den ønskede episode.')
    season = item.get('season')
    show = season.get('show') if isinstance(season, dict) else None
    if not isinstance(show, dict):
        raise BackupError('Episodens sæson/serie mangler; identitet opfindes ikke.')
    ep_id = item.get('id')
    if not isinstance(ep_id, str) or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', ep_id):
        raise BackupError('Episodens katalog-UUID mangler.')
    canonical = item.get('path')
    if not isinstance(canonical, str) or not re.fullmatch(r'/episode/[\w-]+', canonical):
        raise BackupError('Episodens katalogsti er ugyldig.')
    # Numeric aliases are accepted only when the catalogue supplies that exact
    # playable identity. A similar title or a season's first item is not proof.
    alias = path.removeprefix('/episode/').rsplit('_', 1)[-1]
    if canonical != path and not (alias.isdigit() and item.get('customId') == 'urn:dr:ocs:tv:content:playable:' + alias):
        raise BackupError('Katalogsvaret matcher ikke den ønskede episode.')
    watch = item.get('watchPath', canonical)
    if not isinstance(watch, str) or not re.fullmatch(r'/(se|episode)/[\w-]+', watch):
        raise BackupError('Episodens afspilningssti er ugyldig.')
    if (not season.get('id') or item.get('seasonId') != season['id']
            or not show.get('id') or item.get('showId') != show['id']
            or season.get('showId') != show['id']):
        raise BackupError('Episode/sæson/serie-identitet er inkonsistent.')
    if type(season.get('seasonNumber')) is not int or type(item.get('episodeNumber')) is not int:
        raise BackupError('Sæson- eller episodenummer mangler; nummer opfindes ikke.')
    if not isinstance(item.get('title'), str) or not isinstance(show.get('title'), str):
        raise BackupError('Episodens titel eller serienavn mangler.')
    ep = episode_metadata(item, show, season['seasonNumber'])
    return {'url': url, 'title': show['title'], 'complete': True,
            'seasons': [{'id': season['id'], 'season_number': season['seasonNumber'], 'episode_count': 1}],
            'episodes': [ep]}


def single_program_catalog(url, path, item):
    """Standalone programme, bound to the exact observed canonical path.

    Numeric programme aliases have not been observed to resolve. Do not equate
    a legacy URL suffix with customId (they differ for the supplied programme).
    None numbering denotes absent provider facts, not a fictional season zero.
    """
    if not isinstance(item, dict) or item.get('type') != 'program':
        raise BackupError('Kataloget indeholder ikke det ønskede program.')
    identity = item.get('id')
    if not isinstance(identity, str) or not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', identity):
        raise BackupError('Programmets katalog-UUID mangler.')
    if item.get('path') != path:
        raise BackupError('Katalogsvaret matcher ikke det ønskede program.')
    watch = item.get('watchPath', path)
    if watch not in (path, '/se/' + path.removeprefix('/program/')):
        raise BackupError('Programmets afspilningssti matcher ikke katalogstien.')
    title = item.get('title')
    if not isinstance(title, str) or not title.strip():
        raise BackupError('Programmets titel mangler.')
    artwork, provenance = catalog_artwork(item, {})
    for value in provenance.values():
        value['source'] = 'program'
    fields = item.get('customFields')
    fields = fields if isinstance(fields, dict) else {}
    ep = {'id': identity, 'content_type': 'program', 'title': title, 'series': title,
          'season_number': None, 'episode_number': None,
          'duration': item.get('duration'), 'description': item.get('shortDescription', ''),
          'webpage_url': 'https://www.dr.dk/drtv' + path,
          'watch_url': 'https://www.dr.dk/drtv' + watch,
          'geo_restricted': fields.get('IsGeoRestricted'),
          'available_from': fields.get('AvailableFrom'),
          'artwork': artwork, 'metadata_artwork': provenance}
    return {'url': url, 'title': title, 'content_type': 'program', 'complete': True,
            'seasons': [], 'episodes': [ep]}


def discover(url, page_fetch=get_page):
    path = catalog_path(url)
    data = page_fetch(path)
    if path.startswith('/program/'):
        return single_program_catalog(url, path, data.get('item') if isinstance(data, dict) else None)
    if path.startswith('/episode/'):
        return single_episode_catalog(url, path, data.get('item') if isinstance(data, dict) else None)
    item = data['item']
    show = item.get('show') or item
    if path.startswith('/saeson/'):
        seasons = [item]
    else:
        seasons = complete_items(show['seasons'], 'Sæsoner')
        if show.get('availableSeasonCount') is not None and show['availableSeasonCount'] != len(seasons):
            raise BackupError('Sæsonantal stemmer ikke med kataloget.')
    episodes = {}
    season_meta = []
    for season in seasons:
        details = page_fetch(season['path'])['item']
        rows = complete_items(details['episodes'], season['title'])
        expected = details.get('availableEpisodeCount')
        if expected is not None and expected != len(rows):
            raise BackupError('Episodeantal stemmer ikke; kataloget kan være ændret.')
        number = details.get('seasonNumber')
        if not isinstance(number, int):
            raise BackupError('Sæsonnummer mangler; nummer opfindes ikke.')
        season_meta.append({'id': details['id'], 'season_number': number, 'episode_count': len(rows)})
        for ep in rows:
            if ep.get('seasonId') != details['id'] or ep['id'] in episodes:
                raise BackupError('Episode/sæson-identitet er inkonsistent.')
            if not isinstance(ep.get('episodeNumber'), int):
                raise BackupError('Episodenummer mangler.')
            episodes[ep['id']] = episode_metadata(ep, show, number)
    if not episodes:
        raise BackupError('Ingen episoder fundet.')
    return {'url': url, 'title': show['title'], 'complete': True,
            'seasons': season_meta, 'episodes': sorted(episodes.values(), key=lambda e: (e['season_number'], e['episode_number'], e['id']))}


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    tmp.replace(path)


class BrowserPlayback:
    """Use the real web player and observe its authenticated response.

    No fabricated API tokens, alternate clients, geolocation parameters or
    legacy playback endpoints. Secrets remain in a mode-0600 state file.
    """
    def __init__(self, state_path, headless=True, timeout=60):
        self.state_path = Path(state_path).resolve()
        self.headless = headless
        self.timeout = timeout

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        if not self.state_path.is_file():
            raise BackupError('Login mangler. Kør først login-kommandoen.')
        if self.state_path.stat().st_mode & 0o077:
            raise BackupError('Sessionfil er ikke privat: brug chmod 600 på filen.')
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch(headless=self.headless)
            self.context = self.browser.new_context(storage_state=str(self.state_path), locale='da-DK')
            self.page = self.context.new_page()
            self.page.set_default_timeout(10000)
        except Exception:
            self.pw.stop()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.context.storage_state(path=str(self.state_path))
            os.chmod(self.state_path, 0o600)
        finally:
            self.browser.close()
            self.pw.stop()

    def resolve(self, episode, diagnostic=False):
        from playwright.sync_api import TimeoutError as BrowserTimeout
        target = f'/api/account/items/{episode["id"]}/videos'
        captured = []
        def receive(response):
            p = urllib.parse.urlsplit(response.url)
            if p.netloc == 'api.drtv-platform.dr.dk' and p.path == target:
                # Observe presence only: never copy Authorization out of the browser.
                authenticated = bool(response.request.header_value('authorization'))
                try:
                    if diagnostic:
                        # Access failures need no body parsing (often HTML), and
                        # no metadata from an unauthenticated body is reported.
                        payload = response.json() if response.status == 200 and authenticated else None
                        captured.append(playback_diagnostic(episode['id'], response.url,
                                        response.status, authenticated, payload))
                    else:
                        captured.append(authorized_stream(episode['id'], response.url,
                                        response.status, authenticated, response.json()))
                except BackupError as error:
                    captured.append(error)
                except Exception:
                    captured.append(BackupError('Videosvaret kunne ikke læses.'))
        self.page.on('response', receive)
        try:
            self.page.goto(episode['watch_url'], wait_until='domcontentloaded', timeout=45000)
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline and not captured:
                # Consent is optional; select necessary cookies only.
                consent = self.page.get_by_role('button', name=re.compile('tillad udvalgte', re.I))
                if consent.count() and consent.first.is_visible():
                    consent.first.click()
                profiles = self.page.locator('button.profile-circle')
                if profiles.count() and profiles.first.is_visible():
                    if profiles.count() != 1:
                        raise BackupError('Vælg selv en profil med login-kommandoen.')
                    profiles.first.click()
                play = self.page.get_by_role('button', name=re.compile('^afspil$', re.I))
                if play.count() and play.first.is_visible():
                    play.first.click()
                if 'login.dr.dk' in self.page.url:
                    raise BackupError('Session udløbet: kør login igen.')
                self.page.wait_for_timeout(500)
            if not captured:
                raise BackupError('Intet autoriseret videosvar. Kontrollér login, profil, geografisk adgang og afspilning i browseren.')
            if isinstance(captured[0], BackupError):
                raise captured[0]
            self.page.locator('video').evaluate_all('(vs)=>vs.forEach(v=>v.pause())')
            return captured[0]
        except BrowserTimeout:
            raise BackupError('DRTV-browser timeout; prøv igen uden at omgå adgangskrav.') from None
        finally:
            self.page.remove_listener('response', receive)


def safe_component(text):
    text = re.sub(r'[\x00-\x1f/\\\\:*?"<>|]', '_', str(text)).strip('. ')
    return text[:140] or 'Untitled'


def write_playlist(root, report):
    root = Path(root).resolve()
    lines = ['#EXTM3U']
    for result in report['episodes']:
        if result['status'] not in ('downloaded', 'skipped'):
            continue
        relative = Path(result['path']).resolve().relative_to(root)
        title = result['title'].replace('\n', ' ').replace('\r', ' ')
        label = title if result.get('content_type') == 'program' else f'S{result["season_number"]:02d}E{result["episode_number"]:02d} - {title}'
        lines += [f'#EXTINF:-1,{label}', relative.as_posix()]
    path = root / 'episodes.m3u8'
    temp = root / '.episodes.m3u8.tmp'
    temp.write_text('\n'.join(lines) + '\n')
    temp.replace(path)


def pause_between_episodes(minimum, maximum):
    """Wait interruptibly; wall time is display-only, monotonic drives sleep."""
    if not (math.isfinite(minimum) and math.isfinite(maximum) and 0 <= minimum <= maximum):
        raise ValueError('Pause bounds must be finite, nonnegative and minimum <= maximum')
    if maximum == 0:
        return
    duration = random.uniform(minimum, maximum)
    deadline = time.monotonic() + duration
    planned = time.time() + duration
    try:
        next_time = time.strftime('%Y-%m-%d %H:%M:%S %z', time.localtime(planned))
    except (OverflowError, OSError, ValueError):
        next_time = f'Unix {planned:g}'
    while True:
        remaining = max(0.0, deadline - time.monotonic())
        LOG.info('PAUSE: %.3f seconds remaining; next=%s', remaining, next_time)
        if remaining <= 0:
            return
        time.sleep(min(30.0, remaining))


def selected_episodes(episodes, episode_ids=None, limit=0):
    if episode_ids is None:
        return episodes[:limit] if limit else episodes
    requested = set(episode_ids)
    known = {ep['id'] for ep in episodes}
    if not requested or requested - known or limit:
        raise BackupError('Episodevalget er tomt, ændret eller kombineret med --limit. Hent kataloget og vælg igen.')
    return [ep for ep in episodes if ep['id'] in requested]


def run_diagnostics(args, cat):
    """Observe selected player responses without resolving or fetching media."""
    if not getattr(args, 'episode_id', None):
        raise BackupError('Diagnose kræver mindst ét valgt episode-id.')
    rows = selected_episodes(cat['episodes'], args.episode_id, getattr(args, 'limit', 0))
    report = {'episodes': []}
    failed = False

    def retrieval_error():
        return {'classification': 'retrieval_error',
                'summary': 'Afspilningsdiagnosen kunne ikke hentes. Kontrollér login, profil, netværk og browser; ingen adgangskrav omgås.',
                'streams': []}

    def append(ep, diagnostic):
        report['episodes'].append({'id': ep['id'], 'title': ep['title'], 'diagnostic': diagnostic})
        LOG.info('Diagnose: %s (HTTP %s). %s', diagnostic['classification'],
                 diagnostic.get('http_status', 'ukendt'), diagnostic['summary'])

    try:
        with BrowserPlayback(args.state, headless=not args.show_browser) as browser:
            for ep in rows:
                try:
                    diagnostic = browser.resolve(ep, diagnostic=True)
                except Exception:
                    # Even browser/OS error text can carry signed URLs or headers.
                    diagnostic = retrieval_error()
                if diagnostic['classification'] in ('retrieval_error', 'access_blocked'):
                    failed = True
                append(ep, diagnostic)
    except Exception:
        failed = True
        for ep in rows[len(report['episodes']):]:
            append(ep, retrieval_error())
        LOG.error('Diagnose: browsersession kunne ikke åbnes eller afsluttes sikkert.')
    write_json(args.output, report)
    return 1 if failed else 0


def run_media(args, cat):
    from media_backup import download_episode, inspect_manifest, MediaBackupError
    rows = selected_episodes(cat['episodes'], getattr(args, 'episode_id', None), args.limit)
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)

    report = {'series': cat['title'], 'discovered': len(cat['episodes']), 'selected': len(rows),
              'counts': {'authorized': 0, 'downloaded': 0, 'skipped': 0, 'failed': 0}, 'episodes': []}
    # One writer per output root; prevent partial/archive races.
    import fcntl
    with (root / '.backup.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError('En anden backup bruger allerede denne outputmappe.') from None
        write_json(root / 'catalog.json', cat)
        with BrowserPlayback(args.state, headless=not args.show_browser) as browser:
            for index, ep in enumerate(rows):
                if ep.get('content_type') == 'program':
                    LOG.info('Program: %s', ep['title'])
                else:
                    LOG.info('S%02dE%02d %s', ep['season_number'], ep['episode_number'], ep['title'])
                result = {'id': ep['id'], 'season_number': ep['season_number'],
                          'episode_number': ep['episode_number'], 'title': ep['title']}
                if ep.get('content_type') == 'program':
                    result['content_type'] = 'program'
                try:
                    stream = browser.resolve(ep)
                    report['counts']['authorized'] += 1
                    result.update(api_language=stream.get('language'), api_drm=stream.get('drm'),
                                  api_subtitle_count=len(stream.get('subtitles') or []), format=stream.get('format'))
                    if args.command == 'probe':
                        result['manifest_type'] = inspect_manifest(stream['url'])
                        result['status'] = 'authorized'
                    else:
                        if ep.get('content_type') == 'program':
                            from episode_files import episode_stem
                            folder = root / episode_stem(ep)
                        else:
                            folder = root / safe_component(cat['title']) / f'Season {ep["season_number"]:02d}'
                        language = stream.get('language')
                        if language not in ('da', 'dan'):
                            language = None
                        for attempt in range(3):
                            try:
                                done = download_episode(ep, stream['url'], folder,
                                        ffmpeg_location=args.ffmpeg_location, trusted_api_audio_language=language,
                                        api_subtitles=stream.get('subtitles'), subtitle_mode=args.subtitle_mode,
                                        rate_limit=args.rate_limit, max_height=getattr(args, 'max_height', 0))
                                break
                            except MediaBackupError:
                                if attempt == 2:
                                    raise
                                LOG.warning('Episodeforsøg %d fejlede; genoptager om lidt.', attempt + 1)
                                time.sleep(2 ** (attempt + 1))
                                stream = browser.resolve(ep)
                                language = stream.get('language') if stream.get('language') in ('da', 'dan') else None
                        result.update(done)
                        report['counts'][done['status']] += 1
                        from artwork import save_artwork
                        result['artwork'] = save_artwork(ep, done['path'], ffmpeg_location=args.ffmpeg_location)
                        for role, image in result['artwork'].items():
                            if image.get('status') in ('failed', 'preserved'):
                                LOG.warning('BILLEDE (%s): kunne ikke gemmes; videoens verificering er uændret.', role)
                        # Keep original public catalogue metadata next to the file.
                        write_json(Path(done['path']).with_suffix('.metadata.json'), ep)
                        LOG.info('%s: verificeret MP4', done['status'])
                        if done.get('subtitle_status') == 'not_offered':
                            LOG.warning('UNDERTEKSTER: DRTV tilbød ingen til denne episode. JSON-filer er metadata, ikke undertekster.')
                        elif done.get('subtitle_count'):
                            LOG.info('UNDERTEKSTER: %d spor; placering=%s', done['subtitle_count'], args.subtitle_mode)
                except (BackupError, MediaBackupError) as error:
                    result.update(status='failed', error=str(error))
                    report['counts']['failed'] += 1
                    LOG.error('%s', error)
                report['episodes'].append(result)
                write_json(root / 'run-report.json', report)
                if args.command == 'backup':
                    write_playlist(root, report)
                if result['status'] == 'failed' and not args.keep_going:
                    break
                if result['status'] == 'downloaded' and index + 1 < len(rows) and args.pause_max > 0:
                    pause_between_episodes(args.pause_min, args.pause_max)
        write_json(root / 'run-report.json', report)
    LOG.info('Resultat: %s', report['counts'])
    return 1 if report['counts']['failed'] else 0


def interactive_login(args):
    from playwright.sync_api import sync_playwright
    state = Path(args.state).resolve()
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.exists() and state.stat().st_mode & 0o077:
        raise BackupError('Sessionfil skal have rettigheder 600.')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context(storage_state=str(state) if state.exists() else None, locale='da-DK')
        page = context.new_page()
        page.goto(args.url, wait_until='domcontentloaded')
        print('Log ind i det åbnede DRTV-vindue og vælg profil. Skriv aldrig kodeord i terminalen. Ventetid: 5 minutter.', flush=True)
        deadline = time.monotonic() + 300
        try:
            while time.monotonic() < deadline:
                if page.url.startswith('https://www.dr.dk/'):
                    text = page.locator('body').inner_text()
                    profiles = page.locator('button.profile-circle')
                    profile_dialog = profiles.count() and profiles.first.is_visible()
                    if 'LOG UD' in text and not profile_dialog:
                        context.storage_state(path=str(state))
                        os.chmod(state, 0o600)
                        LOG.info('Login gemt privat. Kør probe eller backup.')
                        return 0
                page.wait_for_timeout(1000)
            raise BackupError('Login blev ikke afsluttet inden for fem minutter.')
        finally:
            browser.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['catalog', 'login', 'probe', 'backup', 'diagnose'])
    parser.add_argument('url', nargs='?', default=DEFAULT_URL)
    parser.add_argument('--output', help='Katalog-/diagnosefil eller downloadmappe (default: catalog.json/playback-diagnostic.json/downloads)')
    parser.add_argument('--state', default='.private/browser-state.json', help='Privat Playwright-session, aldrig kodeord')
    parser.add_argument('--limit', type=int, default=0, help='Kun første N episoder; 0 = hele serien')
    parser.add_argument('--episode-id', action='append', help='Hent kun dette episode-id; kan gentages. Kan ikke kombineres med --limit.')
    parser.add_argument('--show-browser', action='store_true')
    parser.add_argument('--keep-going', action='store_true', help='Fortsæt efter fejlede episoder; exitkode stadig 1')
    parser.add_argument('--ffmpeg-location', help='Mappe med komplet ffmpeg og ffprobe')
    parser.add_argument('--max-height', type=int, choices=[0, 480, 720, 1080], default=0,
                        help='Højeste kildeopløsning; 0 = bedste. Ingen opskalering eller videokonvertering.')
    parser.add_argument('--rate-limit', type=int, default=0, help='Download bytes/sekund; 0 = ubegrænset')
    parser.add_argument('--pause-min', type=float, default=0, help='Mindste pause mellem episoder i sekunder')
    parser.add_argument('--pause-max', type=float, default=0, help='Største pause mellem episoder i sekunder; 0 = ingen pause')
    parser.add_argument('--subtitle-mode', choices=['embedded', 'sidecar', 'both'], default='both',
                        help='Undertekster: valgbare spor i MP4, separate filer eller begge (standard). Aldrig burn-in.')
    parser.add_argument('--log-file', default='backup.log')
    parser.add_argument('--catalog-fixture', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error('--limit må ikke være negativ')
    if args.rate_limit < 0:
        parser.error('--rate-limit må ikke være negativ')
    if not (math.isfinite(args.pause_min) and math.isfinite(args.pause_max)
            and 0 <= args.pause_min <= args.pause_max):
        parser.error('--pause-min/--pause-max skal være endelige, ikke-negative og min <= max')
    if args.catalog_fixture and args.command != 'catalog':
        parser.error('Testfixture må kun bruges til catalog, ikke adgang til medier')
    if args.command == 'diagnose' and (not args.episode_id or args.limit):
        parser.error('diagnose kræver --episode-id og kan ikke kombineres med --limit')
    defaults = {'catalog': 'catalog.json', 'diagnose': 'playback-diagnostic.json'}
    args.output = args.output or defaults.get(args.command, 'downloads')
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(args.log_file)])
    try:
        catalog_path(args.url)
        if args.command == 'login':
            return interactive_login(args)
        fetch = get_page
        if args.catalog_fixture:
            data = json.loads(Path(args.catalog_fixture).read_text())
            fetch = lambda path: data
        cat = discover(args.url, fetch)
        if args.command == 'diagnose':
            return run_diagnostics(args, cat)
        if args.command in ('probe', 'backup'):
            return run_media(args, cat)
        write_json(args.output, cat)
        LOG.info('%s: %d sæsoner, %d episoder. Katalog: %s', cat['title'], len(cat['seasons']), len(cat['episodes']), args.output)
        return 0
    except (BackupError, KeyError, ValueError, OSError) as exc:
        if args.command == 'diagnose':
            LOG.error('Diagnose kunne ikke gennemføres; kontrollér katalog, episodevalg, login og outputfil. Ingen adgangsdata logges.')
        else:
            LOG.error('%s', exc)
        return 1
    except KeyboardInterrupt:
        LOG.warning('Afbrudt. Delvise downloads er bevaret til genoptagelse.')
        return 130
    except Exception as exc:
        # Browser/tool exceptions can embed signed URLs or headers.
        LOG.error('Uventet %s. Ingen adgangsdata logges; kontrollér afhængigheder/browser.', type(exc).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
