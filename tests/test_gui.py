"""GUI process adapter tests; no account or external network needed."""
import importlib.util
import queue
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import os
from pathlib import Path


class JobTests(unittest.TestCase):
    def gui(self):
        self.assertIsNotNone(importlib.util.find_spec('drtv_gui'), 'GUI adapter is missing')
        import drtv_gui
        return drtv_gui

    def collect(self, job, timeout=10):
        events = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = job.events.get(timeout=.1)
            except queue.Empty:
                continue
            events.append(event)
            if event[0] == 'done':
                return events
        self.fail('Worker did not finish')

    def test_worker_streams_output_and_reports_exit(self):
        gui = self.gui()
        with tempfile.TemporaryDirectory() as folder:
            job = gui.Job([sys.executable, '-u', '-c', 'print("hello");raise SystemExit(3)'], folder)
            job.start()
            events = self.collect(job)
            self.assertIn(('line', 'hello\n'), events)
            self.assertEqual(events[-1], ('done', 3))

    def test_cancel_reaps_parent_and_inherited_pipe_child(self):
        gui = self.gui()
        self.assertTrue(hasattr(gui.Job, 'cancel'), 'Cancellation is missing')
        child = 'import signal,time;signal.signal(signal.SIGINT,signal.SIG_IGN);print("ready",flush=True);time.sleep(60)'
        parent = f'import subprocess,sys,time;subprocess.Popen([sys.executable,"-u","-c",{child!r}]);time.sleep(60)'
        with tempfile.TemporaryDirectory() as folder:
            job = gui.Job([sys.executable, '-u', '-c', parent], folder)
            job.start()
            try:
                self.assertEqual(job.events.get(timeout=5), ('line', 'ready\n'))
                job.cancel(grace=.2)
                events = self.collect(job, timeout=5)
                self.assertNotEqual(events[-1][1], 0)
                self.assertTrue(job.cancelled)
                self.assertIsNotNone(job.process.poll())
            finally:
                if job.process.poll() is None:
                    import os, signal
                    os.killpg(job.process.pid, signal.SIGKILL)

    def test_failed_start_reports_completion(self):
        gui = self.gui()
        with tempfile.TemporaryDirectory() as folder:
            job = gui.Job(['/nonexistent-drtv-test-executable'], folder)
            job.start()
            events = self.collect(job)
            self.assertEqual(events[-1], ('done', 127))
            self.assertTrue(any(event[0] == 'line' for event in events))


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires a real Tk display')
class WindowTests(unittest.TestCase):
    def test_subtitle_choice_persists_and_reaches_command(self):
        import drtv_gui as gui
        import tkinter as tk
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                self.assertTrue(hasattr(app, 'subtitle_choice'), 'Subtitle choice missing')
                root.update()
                app.subtitle_choice.set('Separat fil ved siden af')
                app.subtitle_choice.event_generate('<<ComboboxSelected>>')
                root.update()
                settings = json.loads((Path(folder) / '.gui/settings.json').read_text())
                self.assertEqual(settings['subtitle_mode'], 'sidecar')
                command = gui.command_for('backup', 'https://www.dr.dk/drtv/serie/test_123',
                                          folder, Path(folder), subtitle_mode='sidecar')
                self.assertEqual(command[command.index('--subtitle-mode') + 1], 'sidecar')
                app.busy(True)
                self.assertTrue(app.subtitle_choice.instate(['disabled']))
                app.busy(False)
                self.assertTrue(app.subtitle_choice.instate(['readonly']))
            finally:
                app.close()
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                self.assertEqual(app.subtitle_choice.get(), 'Separat fil ved siden af')
            finally:
                app.close()

    def test_title_font_is_not_tiny_fixed_fallback(self):
        import drtv_gui as gui
        import tkinter as tk
        import tkinter.font as font
        from tkinter import ttk
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                actual = font.Font(root=root, font=ttk.Style(root).lookup('Title.TLabel', 'font')).actual()
                self.assertGreaterEqual(actual['size'], 20)
            finally:
                app.close()

    def test_busy_close_cancels_worker_and_destroys_window(self):
        import drtv_gui as gui
        import tkinter as tk
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            job = gui.Job([sys.executable, '-u', '-c', 'import time;print("ready",flush=True);time.sleep(60)'], folder)
            job.start()
            self.assertEqual(job.events.get(timeout=5), ('line', 'ready\n'))
            app.job = job
            app.busy(True)
            app.poll_id = root.after(100, app.poll)
            with patch.object(gui.messagebox, 'askyesno', return_value=True):
                app.close()
            deadline = time.monotonic() + 10
            while app.job is not None and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            self.assertIsNone(app.job)
            self.assertTrue(job.cancelled)
            self.assertIsNotNone(job.process.poll())
            with self.assertRaises(tk.TclError):
                root.winfo_exists()

    def test_pasted_url_loads_catalog_and_invalid_url_is_rejected(self):
        import drtv_gui as gui
        self.assertTrue(hasattr(gui, 'App'), 'GUI window is missing')
        import tkinter as tk
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                app.url.set('https://example.com/not-drtv')
                app.start('catalog')
                self.assertIsNone(app.job)
                self.assertIn('DRTV', app.status.get())
                app.url.set('https://www.dr.dk/drtv/serie/fantorangen-og-tallene_622115')
                original = gui.command_for
                def fixture(*args, **kwargs):
                    return original(*args, **kwargs) + ['--catalog-fixture', str(gui.ROOT / 'evidence/series.json')]
                with patch.object(gui, 'command_for', side_effect=fixture):
                    app.start('catalog')
                deadline = time.monotonic() + 10
                while app.job is not None and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.02)
                self.assertIsNone(app.job)
                self.assertEqual(len(app.episodes.get_children()), 11)
                self.assertIn('11 episoder', app.status.get())
                self.assertTrue(app.start_button.instate(['disabled']))
                app.episodes.selection_set(app.episodes.get_children()[0])
                root.update()
                self.assertFalse(app.start_button.instate(['disabled']))
                self.assertTrue(app.stop_button.instate(['disabled']))
                app.url.set('https://www.dr.dk/drtv/serie/another-show_123')
                self.assertEqual(len(app.episodes.get_children()), 0, 'Old catalogue must not describe a new link')
            finally:
                app.close()


if __name__ == '__main__':
    unittest.main()
