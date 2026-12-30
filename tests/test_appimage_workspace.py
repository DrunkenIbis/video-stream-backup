import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import drtv_gui as gui


class AppImageWorkspaceTests(unittest.TestCase):
    def test_external_workspace_is_passed_to_gui(self):
        with tempfile.TemporaryDirectory(prefix='tv data ') as d:
            with patch.dict(os.environ, {'TV_BACKUP_WORKSPACE': d}), patch.object(gui.tk, 'Tk') as tk, patch.object(gui, 'App') as app:
                gui.main()
                app.assert_called_once_with(tk.return_value, workspace=Path(d))
                tk.return_value.mainloop.assert_called_once_with()

    def test_source_launch_keeps_existing_workspace(self):
        env = dict(os.environ)
        env.pop('TV_BACKUP_WORKSPACE', None)
        with patch.dict(os.environ, env, clear=True), patch.object(gui.tk, 'Tk') as tk, patch.object(gui, 'App') as app:
            gui.main()
            app.assert_called_once_with(tk.return_value, workspace=gui.ROOT)
