import json
import os
from pathlib import Path
import tempfile
import unittest

@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class DarkModeTests(unittest.TestCase):
    def test_theme_toggle_persistence_and_controls(self):
        import tkinter as tk
        from tkinter import ttk
        from drtv_gui import App
        with tempfile.TemporaryDirectory() as d:
            r=tk.Tk();a=App(r,workspace=Path(d))
            try:
                self.assertTrue(hasattr(a, 'dark_toggle'), 'Dark mode missing')
                self.assertTrue(a.dark_mode.get())
                style=ttk.Style(r)
                self.assertEqual(style.lookup('TFrame','background'), '#232323')
                self.assertEqual(a.log.cget('background'), '#1b1b1b')
                self.assertEqual(style.lookup('TCombobox','fieldbackground',('readonly',)), '#1b1b1b')
                self.assertEqual(a.start_button.cget('style'), 'Accent.TButton')
                self.assertEqual(style.lookup('Accent.TButton','background'), '#326da8')
                self.assertNotEqual(style.lookup('Accent.TButton','background',('disabled',)), '#326da8')
                self.assertEqual(style.lookup('TButton','relief'), 'flat')
                a.dark_toggle.invoke();r.update()
                self.assertFalse(a.dark_mode.get())
                self.assertEqual(style.lookup('TFrame','background'), '#f3f4f6')
                self.assertFalse(json.loads((a.cache/'settings.json').read_text())['dark_mode'])
                a.busy(True)
                a.dark_toggle.invoke();r.update()
                self.assertTrue(a.quality_choice.instate(['disabled']))
                a.busy(False)
                self.assertTrue(a.quality_choice.instate(['readonly']))
                self.assertEqual(a.log.cget('state'), 'disabled')
                a.dark_toggle.invoke();r.update()
            finally:a.close()
            r=tk.Tk();a=App(r,workspace=Path(d))
            try:self.assertFalse(a.dark_mode.get())
            finally:a.close()
