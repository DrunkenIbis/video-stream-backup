"""Tk status wiring; scanner delay is controlled to test stale network results."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import drtv_gui as gui


class FileStatusPathTests(unittest.TestCase):
    def test_tilde_output_uses_same_home_expansion_as_download(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'HOME': d}):
            ep = dict(id='one', series='Show', title='Episode', season_number=1, episode_number=1)
            self.assertEqual(gui.file_statuses('~', [ep]), {'one': 'Ikke hentet'})


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class FileStatusWindowTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = tk.Tk()
        self.app = gui.App(self.root, workspace=Path(self.tmp.name))
        def cleanup():
            try:
                alive = self.root.winfo_exists()
            except tk.TclError:
                alive = False
            if alive:
                self.app.close()
        self.addCleanup(cleanup)
        self.ep = dict(id='one', series='Show', title='Episode', season_number=1, episode_number=1)

    def pump_until(self, predicate):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(.01)
        self.fail('UI state did not settle')

    def load_catalog(self):
        (self.app.cache/'catalog.json').write_text(json.dumps(dict(title='Show', seasons=[1], episodes=[self.ep])))
        self.app.action = 'catalog'
        self.app.completed()

    def cell(self):
        rows = self.app.episodes.get_children()
        return self.app.episodes.set(rows[0], 'file_status') if rows else None

    def test_rightmost_column_tracks_current_output_and_refresh(self):
        self.assertEqual(self.app.episodes['columns'][-1], 'file_status')
        def scan(folder, episodes):
            return {'one': 'Findes · ikke verificeret' if str(folder).endswith('A') else 'Ikke hentet'}
        with patch.object(gui, 'file_statuses', side_effect=scan):
            self.app.output.set(str(Path(self.tmp.name)/'A'))
            self.load_catalog()
            self.pump_until(lambda: self.cell() == 'Findes · ikke verificeret')
            self.app.output.set(str(Path(self.tmp.name)/'B'))
            self.pump_until(lambda: self.cell() == 'Ikke hentet')
            self.app.refresh_files_button.invoke()
            self.pump_until(lambda: self.cell() == 'Ikke hentet')

    def test_slow_old_root_never_overwrites_new_root_or_new_catalog(self):
        self.assertEqual(self.app.episodes['columns'][-1], 'file_status')
        entered, release = threading.Event(), threading.Event()
        def scan(folder, episodes):
            if str(folder).endswith('A'):
                entered.set()
                release.wait(3)
                return {'one': 'OLD'}
            return {'one': 'NEW'}
        try:
            with patch.object(gui, 'file_statuses', side_effect=scan):
                self.app.output.set(str(Path(self.tmp.name)/'A'))
                self.load_catalog()
                self.pump_until(entered.is_set)
                self.app.output.set(str(Path(self.tmp.name)/'B'))
                self.root.update()
                self.assertNotEqual(self.cell(), 'OLD')
                release.set()
                self.pump_until(lambda: self.cell() == 'NEW')
                self.app.url.set('https://www.dr.dk/drtv/serie/other_2')
                self.root.update()
                self.assertEqual(self.app.episodes.get_children(), ())
        finally:
            release.set()

    def test_close_cancels_ui_timer_while_disk_read_finishes_later(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def scan(folder, episodes):
            entered.set()
            release.wait(3)
            finished.set()
            return {'one': 'late result'}
        try:
            with patch.object(gui, 'file_statuses', side_effect=scan):
                self.load_catalog()
                self.pump_until(entered.is_set)
                self.app.close()
                self.assertIsNone(self.app.file_timer)
                release.set()
                self.assertTrue(finished.wait(2))
                self.assertTrue(self.app.file_closed)

        finally:
            release.set()
