#!/usr/bin/env python3
"""Offline artifact acceptance. No browser, login, media or service execution."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[1]
IMAGE = REPO / 'dist/TV-Stream-Backup-x86_64.AppImage'


def run(command, env=None):
    return subprocess.run([str(x) for x in command], env=env, text=True, capture_output=True, check=True, timeout=180).stdout


def main():
    report = {}
    with IMAGE.open('rb') as handle:
        report['sha256'] = hashlib.file_digest(handle, 'sha256').hexdigest()
    report['version'] = run([IMAGE, '--version']).strip()
    report['help'] = run([IMAGE, '--help'])
    report['service_help'] = run([IMAGE, '--service', '--help'])
    regular = json.loads(run([IMAGE, '--self-test']))
    report['self_test'] = regular
    assert regular['ok']
    assert Path(regular['runtime']).is_dir()
    for key in ('runtime', 'backend', 'chromium', 'python_executable', 'default_ffmpeg', 'browser_path'):
        assert '.mount' not in regular[key]
        if key != 'runtime':
            assert Path(regular[key]).is_relative_to(regular['runtime'])
    # The mounted AppImage has exited: invoke durable backend directly afterward.
    report['after_unmount'] = run([regular['backend'], '-c',
        'import sys,yt_dlp,playwright.sync_api,greenlet; print(sys.executable)']).strip()
    assert report['after_unmount'] == regular['python_executable']
    root = Path(regular['runtime'])
    assert not (root / 'app/.private').exists()
    assert not (root / 'app/.gui').exists()
    metadata = json.loads((root / 'BUILD.json').read_text())
    packaged = sorted(x.name for x in (root / 'app').glob('*.py'))
    assert packaged == sorted(metadata['source_allowlist'])
    report['source_allowlist'] = packaged
    assert not any(x.readlink().is_absolute() or not x.exists() for x in root.rglob('*') if x.is_symlink())
    # A renamed executable and both XDG paths contain spaces. Two cold starts
    # contend for the same lock, demonstrating staging publication/reuse.
    with tempfile.TemporaryDirectory(prefix='AppImage acceptance ', dir=REPO / 'build') as temp:
        temp = Path(temp)
        link = temp / 'TV Stream Backup.AppImage'
        link.symlink_to(IMAGE)
        env = os.environ.copy()
        env.update(XDG_CACHE_HOME=str(temp / 'cache with spaces'),
                   TV_BACKUP_WORKSPACE=str(temp / 'workspace with spaces'))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: json.loads(run([link, '--self-test'], env)), range(2)))
        assert results[0]['runtime'] == results[1]['runtime']
        assert results[0]['workspace'] == str(temp / 'workspace with spaces')
        assert (Path(results[0]['workspace']) / 'downloads').is_dir()
        assert not list((temp / 'cache with spaces/tv-stream-backup/runtime').glob('*.staging-*'))
        report['concurrent_cold_start_with_spaces'] = True
        # Explicit no-FUSE extraction mode, reusing the durable cache.
        extracted = json.loads(run([link, '--appimage-extract-and-run', '--self-test'], env))
        assert extracted['runtime'] == results[0]['runtime']
        report['extract_and_run'] = True
    report['ok'] = True
    output = REPO / 'dist/verification.json'
    output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
