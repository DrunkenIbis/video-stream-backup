#!/usr/bin/env python3
"""Build from pinned local inputs, never from a working directory snapshot.
Run with the project's .venv/bin/python (only allowlisted distributions copied).
"""
from pathlib import Path
import argparse
import hashlib
import importlib.metadata as md
import json
import os
import shutil
import subprocess
import sys
import struct
import zlib
import tempfile

REPO = Path(__file__).resolve().parents[1]
PACK = REPO / 'packaging'
SOURCES = ('drtv_gui.py', 'drtv_backup.py', 'media_backup.py', 'episode_files.py',
           'episode_status.py', 'subscriptions.py', 'subscriptions_ui.py', 'subscription_service.py', 'artwork.py')
PINNED = {'yt-dlp': '2026.12.12.235104dev', 'playwright': '1.66.0', 'greenlet': '3.5.6'}
TOOL_HASH = 'e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03'


def sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def copytree(source, target):
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python-root', type=Path, default=Path('/home/test/.hermes/tools/python-3.14.9+20261021-linux-x64'))
    parser.add_argument('--ffmpeg-root', type=Path, default=Path('/home/test/.hermes/tools/ffmpeg-9.0.1-linux-x64'))
    parser.add_argument('--browser-cache', type=Path, default=Path.home() / '.cache/ms-playwright')
    parser.add_argument('--appimagetool', type=Path, default=PACK / 'tools/appimagetool-x86_64.AppImage')
    args = parser.parse_args()
    if sha(args.appimagetool) != TOOL_HASH:
        raise SystemExit('appimagetool checksum mismatch; explicitly review/update the pin')
    for package, version in PINNED.items():
        if md.version(package) != version:
            raise SystemExit(f'Expected {package} {version}; found {md.version(package)}')
    build = REPO / 'build/appimage'
    appdir = build / 'TV-Stream-Backup.AppDir'
    if appdir.exists():
        shutil.rmtree(appdir)
    payload = appdir / 'payload'
    app = payload / 'app'
    app.mkdir(parents=True)
    for source in SOURCES:
        shutil.copy2(REPO / source, app / source)
    shutil.copy2(REPO / 'requirements.txt', app / 'requirements.txt')
    copytree(args.python_root, payload / 'python')
    deps = payload / 'deps'
    deps.mkdir()
    for package in PINNED:
        distribution = md.distribution(package)
        for entry in distribution.files:
            # RECORD includes executable entry points above site-packages: not needed.
            if '..' in entry.parts or '__pycache__' in entry.parts or entry.suffix == '.pyc':
                continue
            source = Path(distribution.locate_file(entry))
            target = deps / str(entry)
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    copytree(args.ffmpeg_root, payload / 'ffmpeg')
    browser_info = json.loads((deps / 'playwright/driver/package/browsers.json').read_text())
    browsers = payload / 'browsers'
    browsers.mkdir()
    revisions = {}
    for item in browser_info['browsers']:
        if item['name'] in ('chromium', 'chromium-headless-shell', 'ffmpeg'):
            folder = item['name'].replace('-', '_') + '-' + item['revision']
            copytree(args.browser_cache / folder, browsers / folder)
            revisions[item['name']] = item['revision']
    fonts = Path('/usr/share/fonts/liberation-sans-fonts')
    if fonts.is_dir():
        copytree(fonts, payload / 'fonts/liberation-sans')
    font_license = Path('/usr/share/licenses/liberation-sans-fonts')
    if font_license.is_dir():
        copytree(font_license, payload / 'fonts/licenses')
    (payload / 'fonts').mkdir(exist_ok=True)
    (payload / 'fonts/fonts.conf').write_text('''<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include><dir prefix="relative">liberation-sans</dir><cachedir prefix="xdg">fontconfig</cachedir></fontconfig>
''')
    wrapper = app / '.venv/bin/python'
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text('''#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
export PYTHONHOME="$ROOT/python"
export PYTHONPATH="$ROOT/deps:$ROOT/app"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
exec "$ROOT/python/bin/python3" "$@"
''')
    wrapper.chmod(0o755)
    for name in ('launch.py', 'gui_smoke.py'):
        shutil.copy2(PACK / name, payload / name)
    shutil.copy2(PACK / 'bootstrap.py', appdir / 'bootstrap.py')
    shutil.copy2(REPO / 'APPIMAGE.md', payload / 'APPIMAGE.md')
    (appdir / 'AppRun').write_text('''#!/bin/sh
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec env -u PYTHONPATH -u LD_LIBRARY_PATH -u TCL_LIBRARY -u TK_LIBRARY PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONHOME="$HERE/payload/python" "$HERE/payload/python/bin/python3" "$HERE/bootstrap.py" "$@"
''')
    (appdir / 'AppRun').chmod(0o755)
    (appdir / 'tv-stream-backup.desktop').write_text('''[Desktop Entry]
Type=Application
Name=TV Stream Backup
Comment=Authorized TV backup and subscription manager
Exec=AppRun
Icon=tv-stream-backup
Terminal=false
Categories=AudioVideo;Utility;
''')
    (appdir / 'tv-stream-backup.svg').write_text('''<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256"><rect x="16" y="38" width="224" height="164" rx="24" fill="#174960"/><rect x="34" y="56" width="188" height="128" rx="12" fill="#e6f4f1"/><path d="M108 87l58 33-58 33z" fill="#16816d"/><path d="M88 220h80" stroke="#174960" stroke-width="12" stroke-linecap="round"/></svg>''')
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    pixels = bytearray()
    for y in range(256):
        pixels.append(0)
        for x in range(256):
            color = (0, 0, 0, 0)
            if 16 <= x < 240 and 38 <= y < 202 or 88 <= x < 168 and 214 <= y < 226:
                color = (23, 73, 96, 255)
            if 34 <= x < 222 and 56 <= y < 184:
                color = (230, 244, 241, 255)
            if 108 <= x <= 166 and abs(y - 120) <= (166 - x) * 33 / 58:
                color = (22, 129, 109, 255)
            pixels.extend(color)
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', 256, 256, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b'')
    (appdir / 'tv-stream-backup.png').write_bytes(png)
    (appdir / '.DirIcon').symlink_to('tv-stream-backup.png')
    for path in appdir.rglob('*'):
        if not path.is_symlink():
            mode = path.stat().st_mode & 0o777
            path.chmod(mode | 0o444 | (0o111 if path.is_dir() or mode & 0o111 else 0))
    # Full content hashes cover source, launchers, runtimes, dependencies and browser.
    manifest = {}
    for path in sorted(appdir.rglob('*')):
        relative = str(path.relative_to(appdir))
        if path.is_symlink():
            manifest[relative] = {'symlink': os.readlink(path)}
        elif path.is_file():
            manifest[relative] = {'sha256': sha(path), 'mode': path.stat().st_mode & 0o777}
    encoded = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()
    identity = hashlib.sha256(encoded).hexdigest()
    (appdir / 'BUILD_ID').write_text(identity + '\n')
    (payload / 'MANIFEST.json').write_bytes(encoded)
    (payload / 'BUILD.json').write_text(json.dumps({'build_id': identity, 'packages': PINNED,
        'browsers': revisions, 'source_allowlist': SOURCES, 'python': args.python_root.name,
        'ffmpeg': args.ffmpeg_root.name, 'appimagetool_sha256': TOOL_HASH}, indent=2) + '\n')
    # Reuse the already-approved official tool's static type-2 runtime; no second download.
    offset = int(subprocess.check_output([str(args.appimagetool), '--appimage-offset'], text=True).strip())
    runtime = build / 'runtime-x86_64'
    with args.appimagetool.open('rb') as source:
        runtime.write_bytes(source.read(offset))
    # Normalize mtimes for deterministic squashfs; dependency bytes are pinned in MANIFEST.
    epoch = int(os.environ.get('SOURCE_DATE_EPOCH', '1767225600'))
    for path in sorted(appdir.rglob('*'), reverse=True):
        os.utime(path, (epoch, epoch), follow_symlinks=False)
    os.utime(appdir, (epoch, epoch))
    output = REPO / 'dist/TV-Stream-Backup-x86_64.AppImage'
    output.parent.mkdir(exist_ok=True)
    env = os.environ.copy()
    env.update(ARCH='x86_64', SOURCE_DATE_EPOCH=str(epoch))
    # Never truncate an existing image, which may still be running. Publish
    # a completed build atomically; failures leave the previous artifact intact.
    with tempfile.TemporaryDirectory(prefix='.appimage-build-', dir=output.parent) as staging:
        pending = Path(staging) / output.name
        subprocess.run([str(args.appimagetool), '--appimage-extract-and-run', '--no-appstream',
            '--runtime-file', str(runtime), '--comp', 'zstd',
            '--mksquashfs-opt', '-processors', '--mksquashfs-opt', '2',
            str(appdir), str(pending)], check=True, env=env)
        pending.chmod(0o755)
        pending.replace(output)
    result = {'path': str(output), 'size_bytes': output.stat().st_size, 'sha256': sha(output), 'build_id': identity}
    (output.parent / 'build-result.json').write_text(json.dumps(result, indent=2) + '\n')
    (output.parent / (output.name + '.sha256')).write_text(result['sha256'] + '  ' + output.name + '\n')
    shutil.copy2(REPO / 'APPIMAGE.md', output.parent / 'APPIMAGE.md')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
