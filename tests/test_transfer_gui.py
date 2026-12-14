"""Transfer controls: isolated Tk state, no account or external network."""
import os
import tempfile
import unittest
from pathlib import Path


class ConversionTests(unittest.TestCase):
    def test_units_and_bounds(self):
        import drtv_gui as gui
        self.assertTrue(hasattr(gui, 'transfer_options'), 'Transfer settings missing')
        result = gui.transfer_options('1,5', 'MB/s', True, '0', '20', '2', '15')
        self.assertEqual(result, {'rate_limit': 1500000, 'pause_min': 1200, 'pause_max': 8100})
        self.assertEqual(gui.transfer_options('0', 'kB/s', False, 'bad', '', '', ''),
                         {'rate_limit': 0, 'pause_min': 0, 'pause_max': 0})
        for rate in ('nan', 'inf', '-1', 'bad', '0.0000001'):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                gui.transfer_options(rate, 'kB/s', False, '', '', '', '')
        for bounds in [('0', '60', '2', '0'), ('2', '0', '1', '0'), ('-1', '0', '0', '0')]:
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                gui.transfer_options('0', 'MB/s', True, *bounds)


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk display')
class TransferWindowTests(unittest.TestCase):
    def test_persistence_command_and_pause_status(self):
        import drtv_gui as gui
        import tkinter as tk
        with tempfile.TemporaryDirectory() as folder:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                self.assertTrue(hasattr(app, 'rate_value'), 'Transfer controls missing')
                app.rate_value.set('2.5')
                app.rate_unit.set('MB/s')
                app.pause_enabled.set(True)
                app.pause_min_hours.set('0')
                app.pause_min_minutes.set('10')
                app.pause_max_hours.set('1')
                app.pause_max_minutes.set('30')
                app.save_preferences()
                values = app.transfer_values()
                command = gui.command_for('backup', 'https://www.dr.dk/drtv/serie/test_123',
                                          folder, Path(folder), **values)
                for flag, value in [('--rate-limit', '2500000'), ('--pause-min', '600'), ('--pause-max', '5400')]:
                    self.assertEqual(command[command.index(flag) + 1], value)
                app.append('2026 INFO PAUSE: 120 sekunder tilbage\n')
                self.assertIn('120 sekunder', app.status.get())
                app.busy(True)
                self.assertTrue(all(w.instate(['disabled']) for w in app.transfer_controls))
                app.busy(False)
                self.assertTrue(app.rate_unit_choice.instate(['readonly']))
            finally:
                app.close()
            root = tk.Tk()
            app = gui.App(root, workspace=Path(folder))
            try:
                self.assertEqual(app.rate_value.get(), '2.5')
                self.assertEqual(app.transfer_values(), values)
            finally:
                app.close()
