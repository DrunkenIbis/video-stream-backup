#!/usr/bin/env python3
"""Persistent subscriptions; GUI CRUD is local, workers perform one check.

The immutable baseline is the complete first catalogue, not a download ledger.
All later episodes remain eligible so the media engine verifies the actual files
on every pass (and failed episodes remain retryable).
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3

import time
from types import SimpleNamespace

from drtv_backup import catalog_path, discover, run_media

DEFAULT_OPTIONS = dict(state='.private/browser-state.json', ffmpeg_location=None,
                       subtitle_mode='both', max_height=0, rate_limit=0,
                       pause_min=0, pause_max=0)


@contextmanager
def _connect(db_path):
    path = Path(os.path.abspath(os.fspath(db_path)))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    os.chmod(path, 0o600)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL,
                output TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
                interval_minutes INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                next_check REAL NOT NULL DEFAULT 0, last_check REAL,
                status TEXT NOT NULL DEFAULT 'waiting',
                baseline_initialized INTEGER NOT NULL DEFAULT 0,
                baseline TEXT NOT NULL DEFAULT '[]', device INTEGER,
                options TEXT NOT NULL)''')
            conn.execute('PRAGMA user_version=1')
        yield conn
    finally:
        conn.close()


def list_subscriptions(db_path):
    with _connect(db_path) as conn:
        return [dict(row) for row in conn.execute('''SELECT id,url,output,title,
            interval_minutes,enabled,next_check,last_check,status,baseline_initialized
            FROM subscriptions ORDER BY id''')]


def _interval(value):
    if type(value) is not int or not 1 <= value <= 10080:
        raise ValueError('Interval must be an integer from 1 to 10080 minutes')
    return value


def update_subscription(db_path, id, interval_minutes=None, enabled=None, due_now=False):
    changes = {}
    if interval_minutes is not None:
        changes['interval_minutes'] = _interval(interval_minutes)
        changes['next_check'] = time.time() + interval_minutes * 60
    if enabled is not None:
        changes['enabled'] = int(bool(enabled))
    if due_now:
        changes['next_check'] = 0
    if changes:
        with _connect(db_path) as conn, conn:
            conn.execute('UPDATE subscriptions SET ' + ','.join(key + '=?' for key in changes)
                         + ' WHERE id=?', (*changes.values(), id))


def remove_subscription(db_path, id):
    with _connect(db_path) as conn, conn:
        conn.execute('DELETE FROM subscriptions WHERE id=?', (id,))


def add_subscription(db_path, url, output, interval_minutes, options):
    _interval(interval_minutes)
    catalog_path(url)
    supplied = dict(options)
    if supplied.keys() - DEFAULT_OPTIONS.keys():
        raise ValueError('Unknown subscription option')
    frozen = {**DEFAULT_OPTIONS, **supplied}
    if (type(frozen['max_height']) is not int or frozen['max_height'] not in (0, 480, 720, 1080)
            or type(frozen['rate_limit']) is not int or frozen['rate_limit'] < 0
            or frozen['subtitle_mode'] not in ('both', 'embedded', 'sidecar')
            or any(type(frozen[key]) not in (int, float) or not math.isfinite(frozen[key])
                   for key in ('pause_min', 'pause_max'))
            or not 0 <= frozen['pause_min'] <= frozen['pause_max']
            or not frozen['state'] or not os.fspath(output).strip()):
        raise ValueError('Ugyldige downloadindstillinger for abonnementet.')
    if not frozen['ffmpeg_location']:
        frozen['ffmpeg_location'] = None
    for key in ('state', 'ffmpeg_location'):
        if frozen[key] is not None:
            frozen[key] = os.path.abspath(os.fspath(frozen[key]))
    snapshot = json.dumps(frozen, allow_nan=False)
    with _connect(db_path) as conn, conn:
        return conn.execute('''INSERT INTO subscriptions
            (url,output,interval_minutes,options) VALUES (?,?,?,?)''',
            (url, os.path.abspath(os.fspath(output)), interval_minutes, snapshot)).lastrowid


def _finish(db_path, id, status):
    now = time.time()
    with _connect(db_path) as conn, conn:
        conn.execute('''UPDATE subscriptions SET last_check=?,
            next_check=? + interval_minutes*60,status=? WHERE id=?''', (now, now, status, id))


def run_once(db_path, id):
    """Check a due enabled subscription; 0 also means busy/not due/missing.

    The stable sibling lock is never unlinked. All workers must use the same
    database pathname (including across bind mounts). No SQLite transaction is
    held during network/media work, so desktop edits stay responsive.
    """
    import fcntl
    path = Path(db_path).resolve()
    try:
        with _connect(path):
            pass
        fd = os.open(str(path) + '.lock', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            return _run_locked(path, id)
    except KeyboardInterrupt:
        return 130
    except Exception:
        # Storage failures cannot reliably be recorded in that same storage.
        return 1


def _run_locked(db_path, id):
    with _connect(db_path) as conn:
        record = conn.execute('SELECT * FROM subscriptions WHERE id=?', (id,)).fetchone()
    if record is None or not record['enabled'] or record['next_check'] > time.time():
        return 0
    row = dict(record)
    _finish(db_path, id, 'checking')
    try:
        with _quiet_engine():
            code, status = _check(db_path, id, row)
    except KeyboardInterrupt:
        code, status = 130, 'interrupted'
    except Exception as error:
        code, status = 1, 'error: ' + type(error).__name__
    _finish(db_path, id, status)
    return code


def _destination(row):
    import stat
    info = os.stat(row['output'])
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError('Destination is not a directory')
    if row['baseline_initialized'] and info.st_dev != row['device']:
        raise OSError('Destination device changed')
    return info.st_dev


def _check(db_path, id, row):
    device = _destination(row)
    cat = discover(row['url'])
    if _destination(row) != device:
        raise OSError('Destination device changed during discovery')
    if cat.get('complete') is not True:
        raise ValueError('Incomplete catalogue')
    if not row['baseline_initialized']:
        with _connect(db_path) as conn, conn:
            conn.execute('''UPDATE subscriptions SET baseline=?,baseline_initialized=1,
                title=?,device=? WHERE id=?''',
                (json.dumps([ep['id'] for ep in cat['episodes']]), cat['title'], device, id))
        return 0, 'baseline initialized'
    baseline = set(json.loads(row['baseline']))
    candidates = [ep['id'] for ep in cat['episodes'] if ep['id'] not in baseline]
    code = 0
    if candidates:
        options = {**DEFAULT_OPTIONS, **json.loads(row['options'])}
        args = SimpleNamespace(**options, output=row['output'], episode_id=candidates,
                               limit=0, command='backup', show_browser=False, keep_going=True)
        code = run_media(args, cat)
    return code, 'ok' if code == 0 else 'failed'


@contextmanager
def _quiet_engine():
    """One-shot workers emit only our allowlisted status, never engine errors.

    This temporarily changes process-wide logging; run workers as subprocesses,
    never in a desktop thread. Existing engine logging may include signed URLs.
    """
    import logging
    from contextlib import redirect_stdout, redirect_stderr
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
            yield
    finally:
        logging.disable(previous)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--id', required=True, type=int)
    args = parser.parse_args(argv)
    code = run_once(args.db, args.id)
    try:
        row = next((r for r in list_subscriptions(args.db) if r['id'] == args.id), None)
        status = row['status'] if row else 'not found'
        # Statuses are written only by this module; omit all paths and URLs.
        print(f'Subscription {args.id}: {status}; exit={code}', flush=True)
    except Exception:
        print(f'Subscription {args.id}: storage unavailable; exit={code}', flush=True)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
