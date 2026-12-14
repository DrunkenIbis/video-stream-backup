import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import drtv_gui as gui

class BackendInterpreterTests(unittest.TestCase):
    def test_gui_interpreter_does_not_change_download_environment(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);python=root/'.venv/bin/python';python.parent.mkdir(parents=True);python.touch()
            with patch.object(gui,'ROOT',root),patch.object(gui.sys,'executable','/different/gui-python'):
                cmd=gui.command_for('catalog','https://www.dr.dk/drtv/serie/test_1',root/'out',root)
            self.assertEqual(cmd[0],str(python))

@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class CompactWindowTests(unittest.TestCase):
    def test_compact_buttons_preserve_readable_text(self):
        import tkinter as tk
        from tkinter import ttk
        import tkinter.font as font
        with tempfile.TemporaryDirectory() as d:
            r=tk.Tk();a=gui.App(r,workspace=Path(d))
            try:
                r.update()
                padding=tuple(int(x) for x in r.tk.splitlist(ttk.Style(r).lookup('TButton','padding')))
                self.assertEqual(padding,(8,4))
                self.assertLessEqual(a.catalog_button.winfo_height(),34)
                self.assertGreaterEqual(font.nametofont('TkDefaultFont').actual()['size'],10)
                self.assertEqual(ttk.Style(r).lookup('Treeview','rowheight'),26)
            finally:a.close()
