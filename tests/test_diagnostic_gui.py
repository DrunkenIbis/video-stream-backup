import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import drtv_gui as gui

class DiagnosticCommandTests(unittest.TestCase):
    def test_selected_diagnosis_is_not_backup(self):
        command = gui.command_for('diagnose', 'https://www.dr.dk/drtv/serie/test_1', Path('/tmp/report.json'), Path('/tmp/state'), episode_ids=['episode-one'])
        self.assertIn('diagnose', command)
        self.assertNotIn('backup', command)
        self.assertEqual(command[command.index('--episode-id')+1], 'episode-one')
        self.assertNotIn('--max-height', command)
        with self.assertRaises(ValueError):
            gui.command_for('diagnose', 'https://www.dr.dk/drtv/serie/test_1', Path('/tmp/report.json'), Path('/tmp/state'), episode_ids=[])

@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class DiagnosticGuiTests(unittest.TestCase):
    def test_selection_and_readable_report(self):
        import tkinter as tk
        import json
        with tempfile.TemporaryDirectory() as d:
            root=tk.Tk();app=gui.App(root, workspace=Path(d))
            try:
                self.assertTrue(hasattr(app, 'diagnose_button'))
                self.assertTrue(app.diagnose_button.instate(['disabled']))
                app.show_catalog({'title':'Test','episodes':[{'id':'one','title':'Episode','season_number':1,'episode_number':1}]})
                app.episodes.selection_set(app.episodes.get_children());app.selection_changed()
                self.assertFalse(app.diagnose_button.instate(['disabled']))
                app.busy(True)
                self.assertTrue(app.diagnose_button.instate(['disabled']))
                app.busy(False)
                report={'episodes':[{'id':'one','title':'Episode','diagnostic':{'classification':'drm','summary':'DRM angivet af tjenesten','streams':[]}}]}
                (app.cache/'playback-diagnostic.json').write_text(json.dumps(report))
                app.action='diagnose';app.completed();root.update()
                self.assertIn('DRM angivet',app.diagnostic_text.get('1.0','end'))
                self.assertFalse((Path(d)/'downloads').exists())
            finally: app.close()
