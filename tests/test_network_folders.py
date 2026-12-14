import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import drtv_gui as gui


class MountTests(unittest.TestCase):
    def test_kernel_and_gvfs_mounts_and_escaped_spaces(self):
        with tempfile.TemporaryDirectory() as d:
            gvfs = Path(d)/'gvfs'
            gvfs.mkdir()
            share = gvfs/'smb-share:server=nas,share=video'
            share.mkdir()
            mountinfo = '1 0 0:1 / /mnt/My\\040NAS rw - cifs //nas/video rw\n2 0 0:2 / / rw - btrfs /dev/sda rw\n3 0 0:3 / /mnt/nfs rw - nfs4 nas:/video rw\n'
            self.assertEqual(gui.network_folders(mountinfo, gvfs), sorted(['/mnt/My NAS', '/mnt/nfs', str(share)]))


@unittest.skipUnless(os.environ.get('DISPLAY'), 'Requires Tk display')
class FolderWindowTests(unittest.TestCase):
    def test_output_chooser_selects_mount_persists_and_cancel_preserves(self):
        self.assertTrue(hasattr(gui.App, 'choose_output'), 'Network output chooser missing')
        import tkinter as tk
        with tempfile.TemporaryDirectory() as d:
            root = tk.Tk()
            app = gui.App(root, workspace=Path(d)/'app')
            target = Path(d)/'Network video'
            target.mkdir()
            try:
                with patch.object(gui, 'network_folders', return_value=[str(target)]):
                    app.choose(app.output)
                    root.update()
                    self.assertTrue(app.folder_dialog.winfo_exists())
                    app.mount_choice.current(0)
                    app.mount_use_button.invoke()
                    root.update()
                self.assertEqual(app.output.get(), str(target))
                saved = json.loads((app.cache/'settings.json').read_text())
                self.assertEqual(saved['output'], str(target))
                with patch.object(gui, 'network_folders', return_value=[]):
                    app.choose(app.output)
                    root.update()
                    app.folder_dialog.destroy()
                self.assertEqual(app.output.get(), str(target))
            finally:
                app.close()
