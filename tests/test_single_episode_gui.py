"""Direct episode links must survive the desktop-to-backend boundary."""
from pathlib import Path
import unittest

from drtv_gui import command_for


class SingleEpisodeCommandTests(unittest.TestCase):
    def test_numeric_episode_link_and_selected_identity_are_preserved(self):
        url = 'https://www.dr.dk/drtv/episode/00853281380'
        identity = '95dd315a-4729-4bf3-8158-5c276cb7716d'
        for action in ('catalog', 'login', 'diagnose', 'backup'):
            with self.subTest(action=action):
                command = command_for(action, url, Path('/example/output'), Path('/example/workspace'),
                                      episode_ids=[identity])
                self.assertIn(url, command)
                self.assertIn(action, command)
                if action in ('backup', 'diagnose'):
                    self.assertEqual(command[command.index('--episode-id') + 1], identity)
                    self.assertEqual(command.count('--episode-id'), 1)
