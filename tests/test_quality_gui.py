import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import drtv_gui as gui


class QualityCommandTests(unittest.TestCase):
    def test_quality_flag_and_validation(self):
        import inspect
        self.assertIn('max_height', inspect.signature(gui.command_for).parameters)
        command = gui.command_for('backup', 'https://www.dr.dk/drtv/serie/test_1', '/out', Path('/work'), max_height=720)
        self.assertEqual(command[command.index('--max-height')+1], '720')
        for bad in (-1, 999, '720', True):
            with self.assertRaises(ValueError):
                gui.command_for('backup', 'https://www.dr.dk/drtv/serie/test_1', '/out', Path('/work'), max_height=bad)


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class QualityWindowTests(unittest.TestCase):
    def test_default_persistence_busy_and_job_forwarding(self):
        import tkinter as tk
        with tempfile.TemporaryDirectory() as d:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(d))
            try:
                self.assertTrue(hasattr(app, 'quality_choice'), 'Quality chooser missing')
                self.assertEqual(app.quality_label.get(), 'Bedste tilgængelige')
                app.quality_choice.set('Højst 720p')
                app.quality_choice.event_generate('<<ComboboxSelected>>')
                root.update()
                self.assertEqual(json.loads((app.cache/'settings.json').read_text())['max_height'], 720)
                app.busy(True)
                self.assertTrue(app.quality_choice.instate(['disabled']))
                app.busy(False)
                self.assertTrue(app.quality_choice.instate(['readonly']))
                app.url.set('https://www.dr.dk/drtv/serie/test_1')
                app.show_catalog(dict(title='Test',episodes=[dict(id='ep',title='Episode',season_number=1,episode_number=1)]))
                app.select_all_button.invoke();root.update()
                with patch.object(gui.Job, 'start'):
                    app.start('backup')
                    self.assertIsNotNone(app.job)
                    command = app.job.command
                    self.assertEqual(command[command.index('--max-height')+1], '720')
            finally:
                if app.poll_id:root.after_cancel(app.poll_id);app.poll_id=None
                app.job=None
                app.close()
            root = tk.Tk()
            app = gui.App(root, workspace=Path(d))
            try:
                self.assertEqual(app.quality_label.get(), 'Højst 720p')
            finally:app.close()
