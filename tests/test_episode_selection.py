import unittest
import tempfile
import os
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import drtv_backup as cli
import drtv_gui as gui
import json
import test_media_backup as fixtures

class SelectionTests(unittest.TestCase):
    def test_gui_arguments_download_only_selected_local_media(self):
        f = fixtures.MediaTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.make_hls()
        eps = [dict(id=str(n),series='Show',title=str(n),season_number=1,episode_number=n+1,duration=2) for n in range(4)]
        cat = dict(title='Show',episodes=eps,seasons=[1])
        (f.root/'.gui').mkdir()
        command = gui.command_for('backup','https://www.dr.dk/drtv/serie/test_1',f.root/'out',f.root,
                                  episode_ids=['3','1'])
        with patch.object(cli, 'discover', return_value=cat), patch.object(cli, 'BrowserPlayback') as browser:
            resolve = browser.return_value.__enter__.return_value.resolve
            resolve.return_value = dict(url=f.base+'master.m3u8',language='da',subtitles=[])
            self.assertEqual(cli.main(command[3:]), 0)
            self.assertEqual([call.args[0]['id'] for call in resolve.call_args_list], ['1','3'])
        report = json.loads((f.root/'out/run-report.json').read_text())
        self.assertEqual(report['selected'], 2)
        self.assertEqual(report['discovered'], 4)
        self.assertEqual(report['counts']['downloaded'], 2)
        self.assertEqual(len(list((f.root/'out').rglob('*.mp4'))), 2)

    def test_filter_exact_ids_in_catalog_order_and_fail_closed(self):
        rows = [dict(id=str(n)) for n in range(4)]
        self.assertTrue(hasattr(cli, 'selected_episodes'))
        self.assertEqual(cli.selected_episodes(rows, ['3', '1'], 0), [rows[1], rows[3]])
        for ids, limit in [([], 0), (['missing'], 0), (['1'], 2)]:
            with self.assertRaises(cli.BackupError):
                cli.selected_episodes(rows, ids, limit)
        self.assertEqual(cli.selected_episodes(rows, None, 2), rows[:2])

@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class SelectionWindowTests(unittest.TestCase):
    def test_selection_counter_command_and_empty_guard(self):
        import tkinter as tk
        with tempfile.TemporaryDirectory() as d:
            r=tk.Tk();a=gui.App(r, workspace=Path(d))
            try:
                self.assertIn('0', a.start_button['text'])
                self.assertTrue(a.start_button.instate(['disabled']))
                a.url.set('https://www.dr.dk/drtv/serie/test_1')
                eps=[dict(id=str(n),series='Show',title=str(n),season_number=1,episode_number=n+1) for n in range(4)]
                a.show_catalog(dict(title='Show',episodes=eps))
                rows=a.episodes.get_children()
                a.episodes.selection_set(rows[1],rows[3]);r.update()
                self.assertIn('2',a.start_button['text'])
                with patch.object(gui.Job,'start'), patch.object(gui.Job,'cancel'):
                    a.start('backup')
                    command=a.job.command
                    self.assertEqual([command[i+1] for i,x in enumerate(command) if x=='--episode-id'], ['1','3'])
                    self.assertIn('2',a.start_button['text'])
                    a.episodes.selection_set(rows[0]);r.update()
                    self.assertEqual(a.selected_episode_ids(), ['1','3'])
                    if a.poll_id:r.after_cancel(a.poll_id);a.poll_id=None
                    a.job=None;a.busy(False)
                a.clear_selection_button.invoke();r.update()
                self.assertTrue(a.start_button.instate(['disabled']))
                with patch.object(gui.Job,'start') as start:
                    a.start('backup');start.assert_not_called()
                a.select_all_button.invoke();r.update()
                self.assertIn('4',a.start_button['text'])
                a.url.set('https://www.dr.dk/drtv/serie/other_2');r.update()
                self.assertIn('0',a.start_button['text'])
                self.assertTrue(a.start_button.instate(['disabled']))
            finally:
                if a.poll_id:r.after_cancel(a.poll_id);a.poll_id=None
                a.job=None
                a.close()
