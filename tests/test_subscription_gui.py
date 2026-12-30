import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk')
class SubscriptionGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from drtv_gui import App
        self.tmp = tempfile.TemporaryDirectory()
        self.root = tk.Tk()
        self.app = App(self.root, workspace=Path(self.tmp.name))
        self.launch_patch = patch('subscription_service.ensure_background')
        self.launch = self.launch_patch.start()

    def tearDown(self):
        self.app.job = None
        self.app.close()
        self.launch_patch.stop()
        self.tmp.cleanup()

    def test_scheduler_starts_detached_service_not_gui_job(self):
        manager = self.app.subscriptions
        rows = [dict(id='paused', enabled=False, next_check=0),
                dict(id='later', enabled=True, next_check=99999999999)]
        with patch.object(manager, 'records', return_value=rows):
            self.app.job = object()
            manager.tick()
            self.launch.assert_not_called()
            self.app.job = None
            manager.tick()
            self.launch.assert_called_once()
            self.assertIsNone(self.app.job)
            manager.tick()
            self.launch.assert_called_once()

    def test_close_cancels_ui_timer_without_stopping_service(self):
        manager = self.app.subscriptions
        self.assertIsNotNone(manager.timer)
        manager.close()
        self.assertIsNone(manager.timer)
        self.assertTrue(manager.closed)
        self.launch.assert_not_called()

    def test_paused_records_do_not_start_service(self):
        manager = self.app.subscriptions
        with patch.object(manager, 'records', return_value=[dict(enabled=False)]):
            manager.tick()
            self.launch.assert_not_called()

    def test_dialog_add_interval_pause_and_remove_preserve_settings(self):
        manager = self.app.subscriptions
        self.app.output.set(self.tmp.name)
        self.app.quality_label.set('Højst 720p')
        self.app.subscriptions_button.invoke()
        manager.url.set('https://www.dr.dk/drtv/serie/test_1')
        manager.interval.set('17')
        manager.add_button.invoke()
        self.launch.assert_called_once()  # Closing immediately after Add must not lose scheduling.
        self.root.update()
        self.assertLessEqual(manager.remove_button.winfo_rooty() + manager.remove_button.winfo_height(),
                             manager.dialog.winfo_rooty() + manager.dialog.winfo_height())
        rows = manager.records()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['interval_minutes'], 17)
        self.assertFalse(rows[0]['baseline_initialized'])
        self.assertEqual(rows[0]['output'], self.tmp.name)
        manager.interval.set('29')
        manager.interval_button.invoke()
        self.assertEqual(manager.records()[0]['interval_minutes'], 29)
        manager.pause_button.invoke()
        self.assertFalse(manager.records()[0]['enabled'])
        manager.pause_button.invoke()
        self.assertTrue(manager.records()[0]['enabled'])
        manager.check_button.invoke()
        self.assertLessEqual(manager.records()[0]['next_check'], __import__('time').time())
        with patch('subscriptions_ui.messagebox.askyesno', return_value=True):
            manager.remove_button.invoke()
        self.assertEqual(manager.records(), [])
        self.assertEqual(self.app.quality_label.get(), 'Højst 720p')
