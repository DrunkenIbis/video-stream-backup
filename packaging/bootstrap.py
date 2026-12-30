#!/usr/bin/env python3
"""Copy the immutable payload to durable cache before starting any child."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def main():
    appdir = Path(__file__).resolve().parent
    identity = (appdir / 'BUILD_ID').read_text().strip()
    cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'tv-stream-backup' / 'runtime'
    cache = cache.expanduser().absolute()
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)
    target = cache / identity
    with (cache / (identity + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (target / '.complete').is_file():
            if target.exists():
                raise RuntimeError('Incomplete runtime cache: move it aside before retrying: ' + str(target))
            stage = Path(tempfile.mkdtemp(prefix=identity + '.staging-', dir=cache))
            try:
                shutil.copytree(appdir / 'payload', stage, dirs_exist_ok=True, symlinks=True)
                (stage / '.complete').write_text(identity + '\n')
                os.rename(stage, target)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
    env = os.environ.copy()
    # Never leak bootstrap's Python/Tcl/library paths into host Tk.
    for key in ('PYTHONHOME', 'PYTHONPATH', 'LD_LIBRARY_PATH', 'TCL_LIBRARY', 'TK_LIBRARY'):
        env.pop(key, None)
    workspace = Path(env.get('TV_BACKUP_WORKSPACE', str(Path(env.get('XDG_DATA_HOME', str(Path.home() / '.local/share'))) / 'tv-stream-backup'))).expanduser().absolute()
    workspace.mkdir(parents=True, mode=0o700, exist_ok=True)
    (workspace / 'downloads').mkdir(exist_ok=True)
    env.update(TV_BACKUP_WORKSPACE=str(workspace), TV_BACKUP_RUNTIME=str(target),
               TV_BACKUP_BUILD_ID=identity, DRTV_FFMPEG_LOCATION=str(target / 'ffmpeg/bin'),
               PLAYWRIGHT_BROWSERS_PATH=str(target / 'browsers'), PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1')
    env['PATH'] = str(target / 'ffmpeg/bin') + os.pathsep + env.get('PATH', '/usr/bin:/bin')
    # All children now use durable paths, independent of the AppImage mount.
    os.chdir(workspace)
    os.execve(str(target / 'app/.venv/bin/python'),
              [str(target / 'app/.venv/bin/python'), str(target / 'launch.py'), *sys.argv[1:]], env)


if __name__ == '__main__':
    main()
