"""Bounded, unauthenticated DR artwork downloads; never touch video bytes.

Only JPEG/PNG/WebP are accepted. FFprobe checks dimensions, then FFmpeg
actually decodes one frame and writes a metadata-free JPEG. FFmpeg/FFprobe
must be on PATH or supplied with ``ffmpeg_location`` (as for media_backup).
``opener`` is a trusted test seam, not a way to relax the URL policy.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HOST = 'shain-api.drtv-platform.dr.dk'
MAX_BYTES = 8 * 1024 * 1024
MAX_DIMENSION = 8192
MAX_PIXELS = 24_000_000
NETWORK_TIMEOUT = 10
DOWNLOAD_TIMEOUT = 30
PROCESS_TIMEOUT = 20


def _allowed_url(url):
    if not isinstance(url, str) or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https' and parsed.hostname == HOST
                and parsed.port in (None, 443) and parsed.username is None
                and parsed.password is None and not parsed.fragment)
    except ValueError:
        return False


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_url(newurl):
            if fp is not None:
                fp.close()
            raise ValueError('Artwork redirect is not allowed')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, opener):
    if not _allowed_url(url):
        raise ValueError('Artwork source is not allowed')
    # No ambient cookies, authentication, netrc or proxy credentials.
    client = opener if opener is not None else build_opener(ProxyHandler({}), _SafeRedirect())
    request = Request(url, headers={'Accept': 'image/jpeg,image/png,image/webp',
                                    'Accept-Encoding': 'identity'}, method='GET')
    started = time.monotonic()
    with client.open(request, timeout=NETWORK_TIMEOUT) as response:
        if response.status != 200 or not _allowed_url(response.geturl()):
            raise ValueError('Artwork response is not usable')
        length = response.headers.get('Content-Length')
        if length is not None and (int(length) < 0 or int(length) > MAX_BYTES):
            raise ValueError('Artwork exceeds size limit')
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise ValueError('Encoded artwork response is not supported')
        data = bytearray()
        while True:
            if time.monotonic() - started > DOWNLOAD_TIMEOUT:
                raise TimeoutError('Artwork download timed out')
            # HTTPResponse.read1 performs at most one socket read, so a
            # trickling peer cannot indefinitely postpone the deadline check.
            read = getattr(response, 'read1', response.read)
            block = read(min(65536, MAX_BYTES + 1 - len(data)))
            if not block:
                break
            data.extend(block)
            if len(data) > MAX_BYTES:
                raise ValueError('Artwork exceeds size limit')
        if length is not None and len(data) != int(length):
            raise ValueError('Incomplete artwork response')
    return bytes(data)


def _run(command, data=None):
    return subprocess.run(command, input=data, capture_output=True, check=True,
                          timeout=PROCESS_TIMEOUT).stdout


def _codec(data):
    if data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9'):
        return 'mjpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data.endswith(b'IEND\xaeB`\x82'):
        return 'png'
    if (data.startswith(b'RIFF') and data[8:12] == b'WEBP'
            and len(data) >= 20 and int.from_bytes(data[4:8], 'little') + 8 == len(data)):
        return 'webp'
    raise ValueError('Not a supported complete image')


def _image_to_jpeg(data, output, location):
    # Reuse the application's tool-location contract, but not its unbounded runner.
    from media_backup import _tools
    ffmpeg, ffprobe = _tools(location)
    codec = _codec(data)
    input_options = ['-max_alloc', '67108864', '-protocol_whitelist', 'pipe',
                     '-f', 'image2pipe', '-codec_whitelist', codec]
    probe = json.loads(_run([ffprobe, '-v', 'error', *input_options,
                             '-show_entries', 'stream=codec_name,codec_type,width,height',
                             '-of', 'json', 'pipe:0'], data))
    streams = probe.get('streams', [])
    if len(streams) != 1 or streams[0].get('codec_name') != codec:
        raise ValueError('Not a supported image stream')
    width, height = streams[0].get('width', 0), streams[0].get('height', 0)
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION
            and width * height <= MAX_PIXELS):
        raise ValueError('Artwork dimensions exceed limits')
    _run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
          *input_options, '-threads', '1', '-i', 'pipe:0', '-map', '0:v:0',
          '-frames:v', '1', '-an', '-sn', '-dn', '-map_metadata', '-1',
          '-c:v', 'mjpeg', '-threads', '1', '-q:v', '2', '-pix_fmt', 'yuvj420p',
          '-fs', str(MAX_BYTES), '-f', 'image2', '-update', '1', str(output)], data)
    if not 0 < output.stat().st_size <= MAX_BYTES:
        raise ValueError('Invalid JPEG output size')
    encoded = output.read_bytes()
    if _codec(encoded) != 'mjpeg':
        raise ValueError('Invalid JPEG output')
    # Detect any output truncation, including an encoder hitting the size bound.
    _run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
          '-max_alloc', '67108864', '-protocol_whitelist', 'pipe',
          '-f', 'image2pipe', '-codec_whitelist', 'mjpeg', '-threads', '1',
          '-i', 'pipe:0', '-frames:v', '1', '-f', 'null', '-'], encoded)
    return width, height


def _existing(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    # Never open existing user files, including symlinks, even for validation.
    return {'status': 'existing' if stat.S_ISREG(mode) else 'preserved', 'path': str(path)}


def _safe_parent(path):
    # Reject symlinked destination ancestors rather than following them.
    for directory in (path.parent, *path.parent.parents):
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise ValueError('Artwork destination is not a plain directory')


def save_artwork(episode, video_path, *, ffmpeg_location=None, opener=None):
    """Save optional sidecars, returning independent poster/fanart status dicts.

    Regular existing files are ``existing`` without opening or modifying them;
    symlinks and other occupied destinations are ``preserved``. Missing sources
    are ``not_offered``; rejected/unavailable sources or tools are ``failed``.
    Expected failures never escape or include remote URLs/exception details.
    Publication uses an atomic, exclusive hard link; unsupported filesystems
    fail closed rather than replacing files or exposing incomplete JPEGs.
    """
    sources = episode.get('artwork') or {}
    if not isinstance(sources, dict):
        sources = {}
    results = {}
    for role in ('poster', 'fanart'):
        try:
            video = Path(os.path.abspath(video_path))
            destination = video.with_name(video.stem + '-' + role + '.jpg')
            # Missing optional sources require neither directories nor tools.
            if not sources.get(role):
                results[role] = {'status': 'not_offered'}
                continue
            _safe_parent(destination)
            existing = _existing(destination)
            if existing is not None:
                results[role] = existing
                continue
            data = _download(sources[role], opener)
            with tempfile.TemporaryDirectory(prefix='.artwork-', dir=destination.parent) as temp:
                output = Path(temp) / 'complete.jpg'
                width, height = _image_to_jpeg(data, output, ffmpeg_location)
                with output.open('rb') as file:
                    os.fsync(file.fileno())
                try:
                    os.link(output, destination)
                except FileExistsError:
                    results[role] = _existing(destination) or {'status': 'preserved'}
                    continue
            results[role] = {'status': 'downloaded', 'path': str(destination),
                             'width': width, 'height': height}
        except Exception:
            # Network, filesystem, missing tools and decoder errors are all
            # optional-sidecar failures, never grounds to fail a video backup.
            results[role] = {'status': 'failed',
                             'message': 'Artwork source unavailable, unsupported, or could not be saved safely.'}
    return results
