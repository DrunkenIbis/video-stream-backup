#!/usr/bin/env python3
"""Shared headless subscription supervisor and management CLI (Linux)."""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('subscriptions.service')


def _lock_path(db):
    return Path(str(db) + '.service.lock')


def service_running(db):
    try:
        with _lock_path(db).open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        pass
    return False


def ensure_background(db, python=sys.executable):
    """Launch detached; a lifetime flock makes racing launchers harmless."""
    db = Path(db).absolute()
    db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if service_running(db):
        return None
    command = [str(python), str(ROOT / 'subscription_service.py'), '--db', str(db),
               '--log-file', str(db.parent / 'subscriptions.log'), 'serve']
    process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    threading.Thread(target=process.wait, daemon=True).start()
    return process


def _stop_child(child, grace=8):
    if child.poll() is not None:
        return
    try:
        os.killpg(child.pid, signal.SIGINT)
        child.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    except ProcessLookupError:
        child.wait()


def _execute(db, identity, stop, command=None):
    """Own one check process and terminate it on service stop/pause/removal."""
    from subscriptions import list_subscriptions
    command = command or [sys.executable, str(ROOT / 'subscriptions.py'), '--db', str(db), '--id', str(identity)]
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                             start_new_session=True)
    def drain():
        with child.stdout as output:
            for line in output:
                LOG.info('%s', line.rstrip())
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        while child.poll() is None:
            if stop.wait(.25):
                break
            row = next((r for r in list_subscriptions(db) if str(r['id']) == str(identity)), None)
            if row is None or not row['enabled']:
                break
    finally:
        _stop_child(child)
        reader.join(timeout=3)
    return child.returncode


def serve(db, poll_seconds=10):
    from subscriptions import list_subscriptions
    db = Path(db).absolute()
    db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = threading.Event()
    previous = {}
    with _lock_path(db).open('a') as lock:
        os.chmod(_lock_path(db), 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.info('En abonnementsservice kører allerede for denne database.')
            return 0
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, lambda *_: stop.set())
        LOG.info('Abonnementsservice startet; fortsætter uden GUI.')
        try:
            while not stop.is_set():
                try:
                    due = [row for row in list_subscriptions(db)
                           if row['enabled'] and row['next_check'] <= time.time()]
                    if due:
                        row = min(due, key=lambda r: r['next_check'])
                        _execute(db, row['id'], stop)
                except Exception as error:
                    LOG.error('Abonnementstjek afbrudt (%s). Nyt forsøg senere.', type(error).__name__)
                stop.wait(poll_seconds)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            LOG.info('Abonnementsservice stoppet.')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=ROOT / '.gui/subscriptions.sqlite3')
    parser.add_argument('--log-file', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    daemon = commands.add_parser('serve', help='Kør kontinuerligt, uden GUI')
    daemon.add_argument('--poll-seconds', type=float, default=10)
    commands.add_parser('list')
    add = commands.add_parser('add', help='Tilmeld; kun nye episoder efter første tjek')
    add.add_argument('url')
    add.add_argument('--output', required=True)
    add.add_argument('--interval-minutes', type=int, default=60)
    add.add_argument('--state', required=True)
    add.add_argument('--ffmpeg-location', default='')
    add.add_argument('--subtitle-mode', choices=['both', 'embedded', 'sidecar'], default='both')
    add.add_argument('--max-height', type=int, choices=[0, 480, 720, 1080], default=0)
    add.add_argument('--rate-limit', type=int, default=0)
    add.add_argument('--pause-min', type=float, default=0)
    add.add_argument('--pause-max', type=float, default=0)
    for name in ('pause', 'resume', 'check', 'remove'):
        commands.add_parser(name).add_argument('id')
    args = parser.parse_args(argv)
    if args.command == 'serve' and not .1 <= args.poll_seconds <= 3600:
        parser.error('--poll-seconds skal være mellem 0.1 og 3600')
    os.umask(0o077)
    handlers = [logging.StreamHandler()]
    if args.log_file:
        args.log_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handlers = [RotatingFileHandler(args.log_file, maxBytes=5_000_000, backupCount=2, encoding='utf-8')]
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=handlers)
    try:
        from subscriptions import add_subscription, list_subscriptions, update_subscription, remove_subscription
        if args.command == 'serve':
            return serve(args.db, args.poll_seconds)
        if args.command == 'list':
            print(json.dumps(list_subscriptions(args.db), ensure_ascii=False, indent=2))
        elif args.command == 'add':
            options = {name: getattr(args, name) for name in ('state', 'ffmpeg_location', 'subtitle_mode',
                       'max_height', 'rate_limit', 'pause_min', 'pause_max')}
            print(add_subscription(args.db, args.url, args.output, args.interval_minutes, options))
        elif args.command == 'remove':
            remove_subscription(args.db, args.id)
        elif args.command == 'pause':
            update_subscription(args.db, args.id, enabled=False)
        elif args.command == 'resume':
            update_subscription(args.db, args.id, enabled=True, due_now=True)
        elif args.command == 'check':
            update_subscription(args.db, args.id, due_now=True)
        return 0
    except Exception as error:
        LOG.error('Handlingen mislykkedes (%s). Kontrollér link, mappe og indstillinger.', type(error).__name__)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
