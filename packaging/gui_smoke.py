"""Real GUI smoke in a disposable, subscription-free workspace."""
import json
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import tkinter.font as tkfont

RUNTIME = Path(__file__).resolve().parent
sys.path.insert(0, str(RUNTIME / 'app'))
from drtv_gui import App, default_ffmpeg

with tempfile.TemporaryDirectory(prefix='tv-backup-gui-smoke-', dir=os.environ.get('TMPDIR')) as directory:
    workspace = Path(directory)
    (workspace / 'downloads').mkdir()
    root = tk.Tk()
    root.title('TV Stream Backup — offline AppImage smoke')
    app = App(root, workspace=workspace)
    root.update_idletasks()
    print(json.dumps({'gui_smoke': True, 'runtime': str(RUNTIME), 'workspace': str(workspace),
                      'python': sys.executable, 'tk': root.tk.call('info', 'patchlevel'),
                      'font': tkfont.nametofont('TkDefaultFont').actual(),
                      'backend': str(RUNTIME / 'app/.venv/bin/python'),
                      'ffmpeg': default_ffmpeg()}, ensure_ascii=False), flush=True)
    root.after(30000, root.destroy)
    root.mainloop()
