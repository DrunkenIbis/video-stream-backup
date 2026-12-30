#!/usr/bin/env python3
"""Durable runtime entry point. No network activity for --self-test."""
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
APP = ROOT / 'app'
BACKEND = APP / '.venv/bin/python'


def clean_gui_env():
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'LD_LIBRARY_PATH', 'TCL_LIBRARY', 'TK_LIBRARY'):
        env.pop(key, None)
    return env


def gui_interpreter():
    if os.environ.get('TV_BACKUP_BUNDLED_TK') != '1' and Path('/usr/bin/python3').is_file():
        probe = subprocess.run(['/usr/bin/python3', '-s', '-c', 'import tkinter'], env=clean_gui_env(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode == 0:
            return '/usr/bin/python3', clean_gui_env()
    env = os.environ.copy()
    env['FONTCONFIG_FILE'] = str(ROOT / 'fonts/fonts.conf')
    return str(BACKEND), env


def main():
    args = sys.argv[1:]
    if args and args[0] in ('--help', '-h'):
        print('TV Stream Backup\n\nNo arguments: open GUI\n--version: build identity\n--self-test: offline imports, paths and executable versions\n--service [ARGS]: subscription management CLI\n\nTV_BACKUP_WORKSPACE overrides the data directory.\nTV_BACKUP_BUNDLED_TK=1 forces the included Tk fallback.\nXDG_CACHE_HOME controls durable runtime storage. Do not remove it while a subscription service is running.')
        return 0
    if args and args[0] == '--version':
        print('TV Stream Backup ' + os.environ['TV_BACKUP_BUILD_ID'])
        return 0
    if args and args[0] == '--service':
        command = [str(BACKEND), str(APP / 'subscription_service.py'), '--db',
                   str(Path(os.environ['TV_BACKUP_WORKSPACE']) / '.gui/subscriptions.sqlite3'), *args[1:]]
        os.execv(command[0], command)
    if args and args[0] == '--self-test':
        sys.path.insert(0, str(APP))
        modules = ['drtv_gui', 'drtv_backup', 'media_backup', 'artwork', 'episode_files', 'episode_status',
                   'subscriptions', 'subscriptions_ui', 'subscription_service', 'tkinter', 'ssl', 'sqlite3',
                   'yt_dlp', 'playwright.sync_api', 'greenlet']
        for name in modules:
            importlib.import_module(name)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium = Path(pw.chromium.executable_path)
        assert chromium.is_file() and chromium.is_relative_to(ROOT)
        import drtv_gui
        assert drtv_gui.default_ffmpeg() == str(ROOT / 'ffmpeg/bin')
        assert '.mount' not in str(ROOT)
        versions = {}
        for executable in ('ffmpeg', 'ffprobe'):
            result = subprocess.run([str(ROOT / 'ffmpeg/bin' / executable), '-version'],
                                    check=True, text=True, capture_output=True)
            versions[executable] = result.stdout.splitlines()[0]
        print(json.dumps({'ok': True, 'build': os.environ['TV_BACKUP_BUILD_ID'], 'runtime': str(ROOT),
                          'workspace': os.environ['TV_BACKUP_WORKSPACE'], 'backend': str(BACKEND),
                          'python_executable': sys.executable, 'default_ffmpeg': drtv_gui.default_ffmpeg(),
                          'browser_path': os.environ['PLAYWRIGHT_BROWSERS_PATH'],
                          'gui_python': gui_interpreter()[0], 'chromium': str(chromium),
                          'packages': {name: importlib.metadata.version(name) for name in ('yt-dlp', 'playwright', 'greenlet')},
                          'versions': versions, 'imports': modules}, indent=2))
        return 0
    if args and args[0] == '--gui-smoke-test':
        python, env = gui_interpreter()
        os.execve(python, [python, str(ROOT / 'gui_smoke.py')], env)
    if args:
        print('Unknown argument; use --help', file=sys.stderr)
        return 2
    python, env = gui_interpreter()
    os.execve(python, [python, str(APP / 'drtv_gui.py')], env)


if __name__ == '__main__':
    sys.exit(main())
