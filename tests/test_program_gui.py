"""Standalone programmes display no invented episode numbering."""
import os
from pathlib import Path
import tempfile
import unittest
from drtv_gui import App, command_for


class ProgramCommandTests(unittest.TestCase):
    def test_program_url_reaches_all_actions(self):
        url = 'https://www.dr.dk/drtv/program/paw-patrol-_-ready-race-rescue_634949'
        for action in ('catalog', 'login', 'diagnose', 'backup'):
            with self.subTest(action=action):
                command = command_for(action, url, Path('/example/out'), Path('/example/state'),
                                      episode_ids=['selected-program'])
                self.assertIn(url, command)
                if action in ('backup', 'diagnose'):
                    self.assertEqual(command[command.index('--episode-id') + 1], 'selected-program')


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class ProgramDisplayTests(unittest.TestCase):
    def test_program_has_no_fake_episode_number(self):
        import tkinter as tk
        with tempfile.TemporaryDirectory() as directory:
            root = tk.Tk()
            app = App(root, workspace=Path(directory))
            try:
                app.show_catalog({'title': 'Standalone film', 'episodes': [{
                    'id': 'selected-program', 'title': 'Standalone film',
                    'content_type': 'program', 'season_number': 0, 'episode_number': 0}]})
                rows = app.episodes.get_children()
                self.assertEqual(len(rows), 1)
                self.assertEqual(app.episodes.item(rows[0], 'values')[0], 'Program')
                app.episodes.selection_set(rows[0])
                self.assertEqual(app.selected_episode_ids(), ['selected-program'])
            finally:
                app.close()
