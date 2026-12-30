#!/usr/bin/env python3
"""Local Linux GUI for the existing authorized DRTV backup CLI."""
from __future__ import annotations

import queue
import re
import os
import signal
import subprocess
import threading
import json
import math
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from drtv_backup import BackupError, catalog_path, write_json

ROOT = Path(__file__).resolve().parent
QUALITY_CHOICES = {'Bedste tilgængelige': 0, 'Højst 1080p': 1080, 'Højst 720p': 720, 'Højst 480p': 480}
SUBTITLE_MODES = {'Indlejret i MP4 (kan slås fra)': 'embedded',
                  'Separat fil ved siden af': 'sidecar',
                  'Begge dele': 'both'}


def file_statuses(folder, episodes):
    # Imported lazily so all disk inspection remains in the worker thread.
    from episode_status import scan_episode_status
    return scan_episode_status(Path(folder).expanduser(), episodes)


def network_folders(mountinfo=None, gvfs_root=None):
    """List mounted network paths, without connecting or reading share contents."""
    if mountinfo is None:
        try:
            mountinfo = Path('/proc/self/mountinfo').read_text()
        except OSError:
            mountinfo = ''
    folders = set()
    for line in mountinfo.splitlines():
        left, separator, right = line.partition(' - ')
        fields = left.split()
        filesystem = right.split()
        if separator and len(fields) > 4 and filesystem and filesystem[0] in ('cifs', 'smb3', 'nfs', 'nfs4', 'fuse.sshfs', 'fuse.davfs'):
            folders.add(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]))
    gvfs = Path(gvfs_root) if gvfs_root is not None else Path('/run/user') / str(os.getuid()) / 'gvfs'
    try:
        folders.update(str(p) for p in gvfs.iterdir() if p.name.startswith(('smb-share:', 'sftp:', 'dav:', 'davs:', 'ftp:')))
    except OSError:
        pass
    return sorted(folders)


class Job:
    """One owned subprocess session; workers never call Tk."""
    def __init__(self, command, cwd):
        self.command = command
        self.cwd = cwd
        self.events = queue.Queue()
        self.process = None
        self.cancelled = False
        self.finished = threading.Event()

    def start(self):
        try:
            self.process = subprocess.Popen(self.command, cwd=self.cwd, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                            errors='replace', start_new_session=True, bufsize=1)
        except OSError as error:
            self.finished.set()
            self.events.put(('line', f'Kunne ikke starte: {error}\n'))
            self.events.put(('done', 127))
            return
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        with self.process.stdout as output:
            for line in output:
                self.events.put(('line', line))
        code = self.process.wait()
        self.finished.set()
        self.events.put(('done', code))

    def cancel(self, grace=6):
        if self.finished.is_set() or self.cancelled:
            return
        self.cancelled = True
        self._signal(signal.SIGINT)
        timer = threading.Timer(grace, self._kill_if_running)
        timer.daemon = True
        timer.start()

    def _signal(self, sig):
        if self.process is not None:
            try:
                os.killpg(self.process.pid, sig)
            except ProcessLookupError:
                pass

    def _kill_if_running(self):
        if not self.finished.is_set():
            self._signal(signal.SIGKILL)


def transfer_options(rate, unit, enabled, min_hours, min_minutes, max_hours, max_minutes):
    try:
        value = Decimal(str(rate).replace(',', '.'))
        scale = {'kB/s': 1000, 'MB/s': 1000000}[unit]
        if not value.is_finite() or value < 0 or value > 1000000:
            raise ValueError
        speed = int(value * scale)
        if value > 0 and speed == 0:
            raise ValueError
        minimum = maximum = 0
        if enabled:
            low_h, low_m, high_h, high_m = map(int, (min_hours, min_minutes, max_hours, max_minutes))
            if not (0 <= low_h <= 8760 and 0 <= high_h <= 8760 and 0 <= low_m < 60 and 0 <= high_m < 60):
                raise ValueError
            minimum, maximum = low_h * 3600 + low_m * 60, high_h * 3600 + high_m * 60
            if minimum > maximum:
                raise ValueError
    except (ValueError, KeyError, InvalidOperation, OverflowError):
        raise ValueError('Hastighed skal være positiv eller 0. Pauser: timer 0–8760, minutter 0–59 og fra ≤ til.') from None
    return {'rate_limit': speed, 'pause_min': minimum, 'pause_max': maximum}


def command_for(action, url, output, workspace, ffmpeg='', limit=0, keep_going=False, subtitle_mode='both',
                rate_limit=0, pause_min=0, pause_max=0, episode_ids=None, max_height=0):
    catalog_path(url)
    if type(max_height) is not int or max_height not in QUALITY_CHOICES.values():
        raise ValueError('Vælg en gyldig videokvalitet.')
    if action not in ('catalog', 'login', 'backup', 'diagnose') or limit < 0 or subtitle_mode not in SUBTITLE_MODES.values():
        raise ValueError('Ugyldig handling eller episodegrænse.')
    if (type(rate_limit) is not int or rate_limit < 0 or not all(math.isfinite(x) for x in (pause_min, pause_max))
            or not 0 <= pause_min <= pause_max):
        raise ValueError('Ugyldig hastighed eller pausegrænse.')
    backend_python = ROOT / '.venv/bin/python'
    command = [str(backend_python) if backend_python.is_file() else sys.executable, '-u', str(ROOT / 'drtv_backup.py'), action, url,
               '--output', str(output), '--state', str(workspace / '.private/browser-state.json'),
               '--log-file', str(workspace / '.gui/backup.log')]
    if action == 'diagnose':
        if not episode_ids or limit:
            raise ValueError('Markér mindst én episode til diagnose.')
        for identity in episode_ids:
            command += ['--episode-id', str(identity)]
    if action == 'backup':
        if episode_ids is not None:
            if not episode_ids or limit:
                raise ValueError('Markér mindst én episode; episodevalg kan ikke kombineres med en grænse.')
            for identity in episode_ids:
                command += ['--episode-id', str(identity)]
        command += ['--limit', str(limit), '--subtitle-mode', subtitle_mode]
        command += ['--max-height', str(max_height)]
        command += ['--rate-limit', str(rate_limit), '--pause-min', str(pause_min), '--pause-max', str(pause_max)]
        if ffmpeg:
            command += ['--ffmpeg-location', ffmpeg]
        if keep_going:
            command.append('--keep-going')
    return command


def default_ffmpeg():
    configured = os.environ.get('DRTV_FFMPEG_LOCATION', '')
    if configured:
        return configured
    local = Path.home() / '.hermes/tools/ffmpeg-9.0.1-linux-x64/bin'
    return str(local) if (local / 'ffmpeg').is_file() and (local / 'ffprobe').is_file() else ''


class App:
    def __init__(self, root, workspace=ROOT):
        self.root = root
        self.workspace = Path(workspace).resolve()
        self.cache = self.workspace / '.gui'
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.job = None
        self.closing = False
        self.action = None
        self.poll_id = None
        self.catalog_episodes = []
        self.file_rows = {}
        self.file_generation = 0
        self.file_pending = None
        self.file_running = False
        self.file_events = queue.Queue()
        self.file_timer = None
        self.file_closed = False
        settings = {}
        try:
            settings = json.loads((self.cache / 'settings.json').read_text())
            if not isinstance(settings, dict):
                settings = {}
        except (OSError, ValueError):
            pass
        self.url = tk.StringVar(value=settings.get('url', ''))
        self.dark_mode = tk.BooleanVar(value=settings.get('dark_mode', True) is not False)
        self.output = tk.StringVar(value=settings.get('output', str(self.workspace / 'downloads')))
        self.ffmpeg = tk.StringVar(value=settings.get('ffmpeg', default_ffmpeg()))
        self.limit = tk.StringVar(value='0')
        self.keep_going = tk.BooleanVar(value=False)
        self.rate_value = tk.StringVar(value=settings.get('rate_value', '0'))
        self.rate_unit = tk.StringVar(value=settings.get('rate_unit', 'MB/s'))
        self.pause_enabled = tk.BooleanVar(value=settings.get('pause_enabled', False))
        self.pause_min_hours = tk.StringVar(value=settings.get('pause_min_hours', '0'))
        self.pause_min_minutes = tk.StringVar(value=settings.get('pause_min_minutes', '0'))
        self.pause_max_hours = tk.StringVar(value=settings.get('pause_max_hours', '0'))
        self.pause_max_minutes = tk.StringVar(value=settings.get('pause_max_minutes', '0'))
        saved_mode = settings.get('subtitle_mode', 'both')
        saved_height = settings.get('max_height', 0)
        self.quality_label = tk.StringVar(value=next((label for label, height in QUALITY_CHOICES.items()
                                                    if type(saved_height) is int and height == saved_height), 'Bedste tilgængelige'))
        self.subtitle_label = tk.StringVar(value=next((label for label, mode in SUBTITLE_MODES.items()
                                                      if mode == saved_mode), 'Begge dele'))
        self.status = tk.StringVar(value='Indsæt et DRTV-link til en serie, sæson, episode eller et program.')
        root.title('DRTV Backup')
        root.geometry('1000x850')
        root.minsize(900, 760)
        style = ttk.Style(root)
        style.theme_use('clam')
        families = {name.lower() for name in tkfont.families(root)}
        family = next((name for name in ('Noto Sans', 'Adwaita Sans', 'Liberation Sans') if name.lower() in families),
                      tkfont.nametofont('TkDefaultFont').actual()['family'])
        for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont'):
            tkfont.nametofont(name).configure(family=family, size=10)
        style.configure('TButton', padding=(8, 4))
        style.configure('Title.TLabel', font=(family, 22, 'bold'))
        style.configure('Treeview', rowheight=26)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(7, weight=2)
        frame.rowconfigure(10, weight=1)
        ttk.Label(frame, text='DRTV Backup', style='Title.TLabel').grid(row=0, column=0, columnspan=3, sticky='w')
        self.dark_toggle = ttk.Checkbutton(frame, text='Mørkt tema', variable=self.dark_mode, command=self.theme_changed)
        self.dark_toggle.grid(row=0, column=2, sticky='e')
        ttk.Label(frame, text='Privat offlinebibliotek · MP4 · alle lydsprog · kun autoriserede, DRM-frie streams', style='Muted.TLabel').grid(
            row=1, column=0, columnspan=3, sticky='w', pady=(3, 12))
        ttk.Label(frame, text='DRTV-link').grid(row=2, column=0, sticky='w', padx=(0, 12))
        self.url_entry = ttk.Entry(frame, textvariable=self.url)
        self.url_entry.grid(row=2, column=1, sticky='ew', pady=4)
        self.catalog_button = ttk.Button(frame, text='Vis episoder', style='Accent.TButton', command=lambda: self.start('catalog'))
        self.catalog_button.grid(row=2, column=2, padx=(10, 0))
        self.url_entry.bind('<Return>', lambda _: self.start('catalog'))
        ttk.Label(frame, text='Gem i').grid(row=3, column=0, sticky='w')
        self.output_entry = ttk.Entry(frame, textvariable=self.output)
        self.output_entry.grid(row=3, column=1, sticky='ew', pady=4)
        self.folder_button = ttk.Button(frame, text='Vælg mappe…', command=lambda: self.choose(self.output))
        self.folder_button.grid(row=3, column=2, padx=(10, 0))
        ttk.Label(frame, text='FFmpeg-mappe').grid(row=4, column=0, sticky='w')
        self.ffmpeg_entry = ttk.Entry(frame, textvariable=self.ffmpeg)
        self.ffmpeg_entry.grid(row=4, column=1, sticky='ew', pady=4)
        self.ffmpeg_button = ttk.Button(frame, text='Vælg FFmpeg…', command=lambda: self.choose(self.ffmpeg))
        self.ffmpeg_button.grid(row=4, column=2, padx=(10, 0))
        options_wrapper = ttk.Frame(frame)
        options_wrapper.grid(row=5, column=0, columnspan=3, sticky='ew', pady=12)
        options = ttk.Frame(options_wrapper)
        options.pack(fill='x')
        self.select_all_button = ttk.Button(options, text='Markér alle', command=lambda: self.episodes.selection_set(self.episodes.get_children()))
        self.select_all_button.pack(side='left')
        self.clear_selection_button = ttk.Button(options, text='Ryd markering', command=lambda: self.episodes.selection_remove(self.episodes.selection()))
        self.clear_selection_button.pack(side='left', padx=8)
        ttk.Label(options, text='Ctrl+klik / Shift+klik: vælg flere').pack(side='left')
        self.keep_check = ttk.Checkbutton(options, text='Fortsæt efter episodefejl', variable=self.keep_going)
        self.keep_check.pack(side='left', padx=12)
        subtitle_row = ttk.Frame(options_wrapper)
        subtitle_row.pack(fill='x', pady=(10, 0))
        ttk.Label(subtitle_row, text='Undertekster:').pack(side='left')
        self.subtitle_choice = ttk.Combobox(subtitle_row, textvariable=self.subtitle_label,
                                           values=list(SUBTITLE_MODES), state='readonly', width=32)
        self.subtitle_choice.pack(side='left', padx=10)
        self.subtitle_choice.bind('<<ComboboxSelected>>', self.subtitle_changed)
        ttk.Label(subtitle_row, text='Ingen burn-in · kun hvis tilgængelige').pack(side='left')
        rate_row = ttk.Frame(options_wrapper)
        quality_row = ttk.Frame(options_wrapper)
        quality_row.pack(fill='x', pady=(10, 0))
        ttk.Label(quality_row, text='Videokvalitet:').pack(side='left')
        self.quality_choice = ttk.Combobox(quality_row, textvariable=self.quality_label,
                                         values=list(QUALITY_CHOICES), state='readonly', width=23)
        self.quality_choice.pack(side='left', padx=10)
        self.quality_choice.bind('<<ComboboxSelected>>', self.quality_changed)
        ttk.Label(quality_row, text='Aldrig opskalering · ingen genkodning').pack(side='left')
        self.diagnose_button = ttk.Button(quality_row, text='Diagnose af valgte…', state='disabled',
                                          command=lambda: self.start('diagnose'))
        self.diagnose_button.pack(side='right')
        rate_row.pack(fill='x', pady=(10, 0))
        ttk.Label(rate_row, text='Maks. hastighed:').pack(side='left')
        rate_entry = ttk.Entry(rate_row, textvariable=self.rate_value, width=9)
        rate_entry.pack(side='left', padx=8)
        self.rate_unit_choice = ttk.Combobox(rate_row, textvariable=self.rate_unit, values=['kB/s', 'MB/s'],
                                             state='readonly', width=7)
        self.rate_unit_choice.pack(side='left')
        ttk.Label(rate_row, text='  0 = ubegrænset · bytes, ikke bits').pack(side='left')
        pause_row = ttk.Frame(options_wrapper)
        pause_row.pack(fill='x', pady=(10, 0))
        pause_check = ttk.Checkbutton(pause_row, text='Tilfældig pause mellem episoder', variable=self.pause_enabled,
                                      command=self.transfer_changed)
        pause_check.pack(side='left', padx=(0, 10))
        self.transfer_controls = [rate_entry, self.rate_unit_choice, pause_check]
        for label, hours, minutes in [('Fra', self.pause_min_hours, self.pause_min_minutes),
                                      ('til', self.pause_max_hours, self.pause_max_minutes)]:
            ttk.Label(pause_row, text=label).pack(side='left')
            for variable, maximum, unit in [(hours, 8760, 't'), (minutes, 59, 'min')]:
                entry = ttk.Spinbox(pause_row, textvariable=variable, from_=0, to=maximum, width=5)
                entry.pack(side='left', padx=4)
                ttk.Label(pause_row, text=unit).pack(side='left')
                self.transfer_controls.append(entry)
        for widget in self.transfer_controls:
            widget.bind('<FocusOut>', self.transfer_changed)
        self.rate_unit_choice.bind('<<ComboboxSelected>>', self.transfer_changed)
        actions = ttk.Frame(frame)
        actions.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(0, 12))
        self.start_button = ttk.Button(actions, text='Download 0 valgte', style='Accent.TButton', command=lambda: self.start('backup'), state='disabled')
        self.start_button.pack(side='left')
        self.stop_button = ttk.Button(actions, text='Stop', command=self.stop, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        self.login_button = ttk.Button(actions, text='Log ind på DRTV', command=lambda: self.start('login'))
        self.login_button.pack(side='left')
        self.subscriptions_button = ttk.Button(actions, text='Abonnementer…', command=lambda: self.subscriptions.show())
        self.subscriptions_button.pack(side='left', padx=8)
        ttk.Button(actions, text='Åbn downloadmappe', command=self.open_folder).pack(side='right')
        self.refresh_files_button = ttk.Button(actions, text='Opdatér filstatus', command=self.refresh_file_status)
        self.refresh_files_button.pack(side='right', padx=8)
        listing = ttk.Frame(frame)
        listing.grid(row=7, column=0, columnspan=3, sticky='nsew')
        self.episodes = ttk.Treeview(listing, columns=('number', 'title', 'file_status'), show='headings', height=7)
        self.episodes.heading('number', text='Episode')
        self.episodes.heading('title', text='Titel')
        self.episodes.heading('file_status', text='Filstatus · valgt mappe')
        self.episodes.column('number', width=95, stretch=False)
        self.episodes.column('title', width=380, minwidth=180)
        self.episodes.column('file_status', width=270, minwidth=240, stretch=False)
        scroll = ttk.Scrollbar(listing, orient='vertical', command=self.episodes.yview)
        self.episodes.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.episodes.pack(fill='both', expand=True)
        self.episodes.bind('<<TreeviewSelect>>', self.selection_changed)
        self.progress = ttk.Progressbar(frame, mode='indeterminate')
        self.progress.grid(row=8, column=0, columnspan=3, sticky='ew', pady=(12, 8))
        ttk.Label(frame, textvariable=self.status, wraplength=900).grid(row=9, column=0, columnspan=3, sticky='w')
        mono = 'Liberation Mono' if 'liberation mono' in families else 'TkFixedFont'
        self.log = ScrolledText(frame, height=6, wrap='word', state='disabled', font=(mono, 10),
                                borderwidth=0, highlightthickness=1, padx=8, pady=6)
        self.log.grid(row=10, column=0, columnspan=3, sticky='nsew', pady=(10, 0))
        self.controls = [self.url_entry, self.output_entry, self.ffmpeg_entry, self.catalog_button,
                         self.folder_button, self.ffmpeg_button, self.select_all_button, self.clear_selection_button, self.keep_check,
                         self.start_button, self.login_button, self.subtitle_choice, self.quality_choice,
                         self.diagnose_button] + self.transfer_controls
        self.url_entry.focus_set()
        self.url.trace_add('write', self.url_changed)
        self.output.trace_add('write', self.refresh_file_status)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.apply_theme()
        from subscriptions_ui import SubscriptionManager
        self.subscriptions = SubscriptionManager(self)

    def apply_theme(self):
        dark = self.dark_mode.get()
        bg, field, fg = ('#232323', '#1b1b1b', '#eeeeee') if dark else ('#f3f4f6', '#ffffff', '#20242b')
        button, hover, border = ('#2c2c2c', '#383838', '#414141') if dark else ('#e3e7ed', '#d2dbe6', '#a8b2c0')
        muted = '#b0b0b0' if dark else '#616975'
        selected = '#326da8'
        style = ttk.Style(self.root)
        self.root.configure(background=bg)
        style.configure('.', background=bg, foreground=fg, bordercolor=border,
                        darkcolor=bg, lightcolor=border, troughcolor=field, selectbackground=selected,
                        selectforeground='#ffffff', insertcolor=fg)
        for name in ('TFrame', 'TLabel', 'TCheckbutton'):
            style.configure(name, background=bg, foreground=fg)
        style.configure('Muted.TLabel', foreground=muted)
        style.configure('TButton', relief='flat', borderwidth=1, lightcolor=border, darkcolor=border)
        style.map('TButton', bordercolor=[('focus', selected), ('!focus', border)],
                  lightcolor=[('focus', selected), ('!focus', border)],
                  darkcolor=[('focus', selected), ('!focus', border)])
        style.map('TCheckbutton', background=[('active', bg)], foreground=[('disabled', muted)],
                  indicatorbackground=[('disabled', button), ('selected', selected), ('!selected', field)])
        for name in ('TButton', 'Treeview.Heading', 'TScrollbar'):
            style.configure(name, background=button, foreground=fg, arrowcolor=fg)
            style.map(name, background=[('disabled', bg), ('pressed', selected), ('active', hover)],
                      foreground=[('disabled', muted), ('pressed', '#ffffff')])
        style.configure('Accent.TButton', background=selected, foreground='#ffffff',
                        bordercolor=selected, lightcolor=selected, darkcolor=selected)
        style.map('Accent.TButton',
                  background=[('disabled', button), ('pressed', '#245383'), ('active', '#3c7fbe')],
                  foreground=[('disabled', muted), ('!disabled', '#ffffff')],
                  bordercolor=[('focus', '#8ebdf0'), ('disabled', border), ('!disabled', selected)],
                  lightcolor=[('focus', '#8ebdf0'), ('disabled', border), ('!disabled', selected)],
                  darkcolor=[('focus', '#8ebdf0'), ('disabled', border), ('!disabled', selected)])
        for name in ('TEntry', 'TCombobox', 'TSpinbox'):
            style.configure(name, fieldbackground=field, background=button, foreground=fg,
                            arrowcolor=fg, insertcolor=fg, borderwidth=1, lightcolor=border, darkcolor=border)
            style.map(name, bordercolor=[('focus', selected), ('!focus', border)],
                      lightcolor=[('focus', selected), ('!focus', border)],
                      darkcolor=[('focus', selected), ('!focus', border)])
            style.map(name, fieldbackground=[('disabled', bg), ('readonly', field)],
                      foreground=[('disabled', muted), ('readonly', fg)],
                      selectbackground=[('!disabled', selected)], selectforeground=[('!disabled', '#ffffff')])
        style.configure('Treeview', background=field, fieldbackground=field, foreground=fg)
        style.map('Treeview', background=[('selected', selected)], foreground=[('selected', '#ffffff')])
        style.configure('Treeview.Heading', relief='flat')
        style.configure('Horizontal.TProgressbar', background=selected, troughcolor=field,
                        borderwidth=0, thickness=4, lightcolor=selected, darkcolor=selected)
        self.log.configure(background=field, foreground=fg, insertbackground=fg,
                           selectbackground=selected, selectforeground='#ffffff',
                           highlightbackground=border, highlightcolor=selected)
        self.log.frame.configure(background=bg)
        self.log.vbar.configure(background=button, activebackground=hover, troughcolor=field,
                                highlightbackground=bg)
        # ttk popup lists are classic Tk Listboxes, not ttk widgets.
        for option, value in [('background', field), ('foreground', fg),
                              ('selectBackground', selected), ('selectForeground', '#ffffff')]:
            self.root.option_add('*TCombobox*Listbox.' + option, value)
        combos = [self.subtitle_choice, self.quality_choice, self.rate_unit_choice]
        if hasattr(self, 'mount_choice') and self.mount_choice.winfo_exists():
            combos.append(self.mount_choice)
        for combo in combos:
            popup = self.root.tk.call('ttk::combobox::PopdownWindow', str(combo))
            self.root.tk.call(str(popup) + '.f.l', 'configure', '-background', field,
                              '-foreground', fg, '-selectbackground', selected, '-selectforeground', '#ffffff')

    def theme_changed(self):
        self.apply_theme()
        try:
            self.save_preferences()
        except OSError:
            self.status.set('Temaet er ændret, men kunne ikke gemmes på disken.')

    def url_changed(self, *_):
        self.catalog_episodes = []
        self.file_rows = {}
        self.file_generation += 1
        self.file_pending = None
        self.episodes.delete(*self.episodes.get_children())
        self.selection_changed()
        if not self.job:
            self.status.set('Nyt link. Klik Vis episoder, og markér dem du vil hente.')

    def selected_episode_ids(self):
        chosen = set(self.episodes.selection())
        return [str(ep['id']) for ep in self.catalog_episodes if self.file_rows.get(str(ep['id'])) in chosen]

    def selection_changed(self, *_):
        if self.job:
            if self.action == 'backup' and self.episodes.selection() != self.active_selection:
                self.episodes.selection_set(self.active_selection)
            return
        count = len(self.selected_episode_ids())
        self.start_button.configure(text=f'Download {count} valgte')
        self.start_button.state(['!disabled'] if count else ['disabled'])
        self.diagnose_button.state(['!disabled'] if count else ['disabled'])

    def show_catalog(self, cat):
        self.episodes.delete(*self.episodes.get_children())
        self.catalog_episodes = [dict(ep, series=ep.get('series') or cat['title']) for ep in cat['episodes']]
        self.file_rows = {}
        for ep in self.catalog_episodes:
            number = 'Program' if ep.get('content_type') == 'program' else f'S{ep["season_number"]:02d}E{ep["episode_number"]:02d}'
            row = self.episodes.insert('', 'end', values=(number, ep['title'], 'Kontrollerer…'))
            self.file_rows[str(ep['id'])] = row
        self.selection_changed()
        self.refresh_file_status()

    def refresh_file_status(self, *_):
        if self.file_closed:
            return
        self.file_generation += 1
        self.file_pending = (self.file_generation, self.output.get().strip(), list(self.catalog_episodes)) if self.catalog_episodes else None
        for row in self.file_rows.values():
            self.episodes.set(row, 'file_status', 'Kontrollerer…')
        if self.file_timer:
            self.root.after_cancel(self.file_timer)
        self.file_timer = self.root.after(200, self.poll_file_status)

    def poll_file_status(self):
        self.file_timer = None
        if self.file_closed:
            return
        while True:
            try:
                generation, statuses = self.file_events.get_nowait()
            except queue.Empty:
                break
            self.file_running = False
            if generation == self.file_generation:
                for identity, row in self.file_rows.items():
                    self.episodes.set(row, 'file_status', statuses.get(identity, 'Ukendt status'))
        if not self.file_running and self.file_pending:
            generation, folder, episodes = self.file_pending
            self.file_pending = None
            self.file_running = True
            self.file_started = time.monotonic()
            events = self.file_events
            def work():
                try:
                    statuses = file_statuses(folder, episodes) if folder else {str(ep['id']): 'Vælg en mappe' for ep in episodes}
                except Exception:
                    statuses = {str(ep['id']): 'Kunne ikke kontrollere' for ep in episodes}
                events.put((generation, statuses))
            threading.Thread(target=work, daemon=True).start()
        if self.file_running or self.file_pending:
            if self.file_running and time.monotonic() - self.file_started > 5:
                for row in self.file_rows.values():
                    self.episodes.set(row, 'file_status', 'Afventer mappe…')
            self.file_timer = self.root.after(100, self.poll_file_status)
        elif self.job and self.action == 'backup':
            self.file_timer = self.root.after(3000, self.refresh_file_status)

    def close_file_status(self):
        self.file_closed = True
        self.file_pending = None
        if self.file_timer:
            self.root.after_cancel(self.file_timer)
            self.file_timer = None

    def save_preferences(self):
        write_json(self.cache / 'settings.json', {'url': self.url.get().strip(),
                   'output': str(Path(self.output.get()).expanduser().resolve()), 'ffmpeg': self.ffmpeg.get(),
                   'subtitle_mode': SUBTITLE_MODES[self.subtitle_label.get()],
                   'max_height': QUALITY_CHOICES[self.quality_label.get()],
                   'dark_mode': self.dark_mode.get(),
                   'rate_value': self.rate_value.get(), 'rate_unit': self.rate_unit.get(),
                   'pause_enabled': self.pause_enabled.get(),
                   'pause_min_hours': self.pause_min_hours.get(), 'pause_min_minutes': self.pause_min_minutes.get(),
                   'pause_max_hours': self.pause_max_hours.get(), 'pause_max_minutes': self.pause_max_minutes.get()})

    def transfer_values(self):
        return transfer_options(self.rate_value.get(), self.rate_unit.get(), self.pause_enabled.get(),
                                self.pause_min_hours.get(), self.pause_min_minutes.get(),
                                self.pause_max_hours.get(), self.pause_max_minutes.get())

    def transfer_changed(self, *_):
        try:
            self.transfer_values()
            self.save_preferences()
        except (ValueError, OSError) as error:
            self.status.set(f'Indstillinger: {error}')

    def subtitle_changed(self, *_):
        try:
            self.save_preferences()
        except OSError:
            self.status.set('Undertekstvalget kunne ikke gemmes på disken.')

    def quality_changed(self, *_):
        try:
            self.save_preferences()
            self.status.set('Videokvalitet: ' + self.quality_label.get() + '. Lavere opløsning bevares; ingen opskalering.')
        except OSError:
            self.status.set('Kvalitetsvalget kunne ikke gemmes på disken.')

    def choose(self, variable):
        if variable is self.output:
            self.choose_output()
            return
        folder = filedialog.askdirectory(parent=self.root, initialdir=variable.get() or str(Path.home()))
        if folder:
            variable.set(folder)

    def choose_output(self):
        if hasattr(self, 'folder_dialog') and self.folder_dialog.winfo_exists():
            return
        dialog = self.folder_dialog = tk.Toplevel(self.root)
        dialog.title('Vælg gemmested — lokalt eller netværk')
        dialog.transient(self.root)
        dialog.minsize(650, 260)
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Tilsluttede netværksdrev', style='Title.TLabel').pack(anchor='w')
        self.mount_choice = ttk.Combobox(frame, state='readonly', width=75)
        self.mount_choice.pack(fill='x', pady=12)
        message = tk.StringVar()
        ttk.Label(frame, textvariable=message, wraplength=620).pack(anchor='w')

        def refresh():
            paths = network_folders()
            self.mount_choice.configure(values=paths)
            self.mount_choice.set(paths[0] if paths else '')
            self.mount_use_button.state(['!disabled'] if paths else ['disabled'])
            browse_mount.state(['!disabled'] if paths else ['disabled'])
            message.set('Vælg et drev eller en undermappe. Tilslut nye delinger i GNOME Filer → Andre placeringer, og tryk Opdatér. '
                        'Netværksdrevet skal forblive tilsluttet under download. Skriveadgang og filsystemfunktioner afhænger af mountet.')

        def accept(folder):
            if folder:
                previous = self.output.get()
                self.output.set(folder)
                try:
                    self.save_preferences()
                except OSError:
                    self.output.set(previous)
                    message.set('Valget kunne ikke gemmes. Kontrollér lokal diskplads/adgang.')
                    return
                self.status.set('Gemmested valgt: ' + folder)
                dialog.destroy()

        def browse(initial):
            folder = filedialog.askdirectory(parent=dialog, initialdir=initial or str(Path.home()), mustexist=True)
            accept(folder)

        buttons = ttk.Frame(frame)
        buttons.pack(fill='x', pady=(16, 8))
        self.mount_use_button = ttk.Button(buttons, text='Brug dette netværksdrev', command=lambda: accept(self.mount_choice.get()))
        self.mount_use_button.pack(side='left')
        browse_mount = ttk.Button(buttons, text='Vælg undermappe…', command=lambda: browse(self.mount_choice.get()))
        browse_mount.pack(side='left', padx=8)
        ttk.Button(buttons, text='Opdatér', command=refresh).pack(side='left')
        bottom = ttk.Frame(frame)
        bottom.pack(fill='x')
        ttk.Button(bottom, text='Vælg lokal mappe / anden mountsti…', command=lambda: browse(self.output.get())).pack(side='left')
        ttk.Button(bottom, text='Annuller', command=dialog.destroy).pack(side='right')
        dialog.bind('<Escape>', lambda _: dialog.destroy())
        refresh()
        dialog.grab_set()

    def append(self, text):
        if not self.job or not self.job.cancelled:
            if 'PAUSE:' in text:
                self.status.set(text.split('PAUSE:', 1)[1].strip())
            elif ' INFO S' in text:
                self.status.set(text.split(' INFO ', 1)[1].strip())
        self.log.configure(state='normal')
        self.log.insert('end', text)
        if int(self.log.index('end-1c').split('.')[0]) > 1200:
            self.log.delete('1.0', '200.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def busy(self, active):
        for control in self.controls:
            control.state(['disabled'] if active else ['!disabled'])
        self.stop_button.state(['!disabled'] if active else ['disabled'])
        if active:
            self.progress.start(12)
        else:
            self.progress.stop()
            self.selection_changed()

    def start(self, action):
        if self.job or self.closing:
            return
        try:
            url = self.url.get().strip()
            catalog_path(url)
            if not self.output.get().strip():
                raise ValueError('Vælg en downloadmappe.')
            episode_ids = self.selected_episode_ids() if action in ('backup', 'diagnose') else None
            if action in ('backup', 'diagnose') and not episode_ids:
                raise ValueError('Klik Vis episoder og markér mindst én episode i listen.')
            limit = 0
            output = Path(self.output.get()).expanduser().resolve()
            target = self.cache / 'catalog.json' if action == 'catalog' else output
            if action == 'diagnose':
                target = self.cache / 'playback-diagnostic.json'
            command = command_for(action, url, target, self.workspace,
                                  self.ffmpeg.get().strip(), limit, self.keep_going.get(),
                                  subtitle_mode=SUBTITLE_MODES[self.subtitle_label.get()], episode_ids=episode_ids,
                                  max_height=QUALITY_CHOICES[self.quality_label.get()], **self.transfer_values())
            self.save_preferences()
            if action == 'diagnose':
                target.unlink(missing_ok=True)
        except (BackupError, ValueError, OSError) as error:
            self.status.set(f'DRTV-job kan ikke starte: {error}')
            return
        self.action, self.active_output = action, output
        self.active_selection = self.episodes.selection()
        self.busy(True)
        if action == 'backup':
            self.start_button.configure(text=f'Downloader {len(episode_ids)} valgte')
        self.status.set({'catalog': 'Henter sæsoner og episoder…',
                         'diagnose': 'Undersøger afspilningsoplysninger for valgte episoder. Ingen backup startes.',
                         'backup': f'Behandler {len(episode_ids or [])} valgte episoder. Allerede verificerede filer springes over.',
                         'login': 'Log ind i browseren, og vælg profil. Kodeord skal kun skrives hos DR.'}[action])
        self.append(f'\n── {action}: {url} ──\n')
        self.job = Job(command, self.workspace)
        self.job.start()
        self.refresh_file_status()
        self.poll_id = self.root.after(100, self.poll)

    def poll(self):
        self.poll_id = None
        job = self.job
        for _ in range(150):
            try:
                kind, value = job.events.get_nowait()
            except queue.Empty:
                break
            if kind == 'line':
                self.append(value)
            else:
                self.job = None
                self.busy(False)
                if self.closing:
                    self.root.destroy()
                    return
                if job.cancelled:
                    self.status.set('Stoppet. Delvise downloads er bevaret. Start igen for at genoptage.')
                elif value:
                    self.status.set(f'Ikke fuldført (exitkode {value}). Se loggen; prøv eventuelt at logge ind igen.')
                    if self.action == 'diagnose' and (self.cache / 'playback-diagnostic.json').is_file():
                        self.completed()
                else:
                    self.completed()
                self.refresh_file_status()
                return
        self.poll_id = self.root.after(100, self.poll)

    def completed(self):
        try:
            if self.action == 'catalog':
                cat = json.loads((self.cache / 'catalog.json').read_text())
                self.show_catalog(cat)
                self.status.set(f'{cat["title"]} · {len(cat["seasons"])} sæson(er) · {len(cat["episodes"])} episoder')
            elif self.action == 'login':
                self.status.set('Login gemt privat. Du kan nu starte download.')
            elif self.action == 'diagnose':
                self.show_diagnostic_report()
            else:
                if not self.catalog_episodes and (self.active_output / 'catalog.json').is_file():
                    self.show_catalog(json.loads((self.active_output / 'catalog.json').read_text()))
                report = json.loads((self.active_output / 'run-report.json').read_text())
                counts = report['counts']
                missing = sum(ep.get('subtitle_status') == 'not_offered' for ep in report.get('episodes', []))
                self.status.set(f'Færdig: {counts["downloaded"]} hentet, {counts["skipped"]} allerede verificeret, {counts["failed"]} fejl.'
                                + (f' {missing} episode(r) uden tilbudte undertekster.' if missing else ''))
                self.refresh_file_status()
        except (OSError, ValueError, KeyError) as error:
            self.status.set(f'Processen sluttede, men resultatet kunne ikke læses: {type(error).__name__}. Se loggen.')

    def show_diagnostic_report(self):
        report = json.loads((self.cache / 'playback-diagnostic.json').read_text())
        dialog = tk.Toplevel(self.root)
        dialog.title('TV · Afspilningsdiagnose')
        dialog.geometry('850x500')
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Afspilningsdiagnose', style='Title.TLabel').pack(anchor='w')
        ttk.Label(frame, text='Tjenestens oplysninger — ikke en dekryptering eller garanti for download. Ingen backup startet.',
                  wraplength=800).pack(anchor='w', pady=8)
        self.diagnostic_text = ScrolledText(frame, wrap='word', borderwidth=0, height=8,
                                            background=self.log.cget('background'), foreground=self.log.cget('foreground'),
                                            font='TkDefaultFont')
        self.diagnostic_text.pack(fill='both', expand=True)
        for episode in report['episodes']:
            diagnostic = episode['diagnostic']
            self.diagnostic_text.insert('end', episode['title'] + '\n' + diagnostic['summary'] + '\n')
            for stream in diagnostic.get('streams', []):
                self.diagnostic_text.insert('end', '  ' + json.dumps(stream, ensure_ascii=False) + '\n')
            self.diagnostic_text.insert('end', '\n')
        self.diagnostic_text.configure(state='disabled')
        ttk.Button(frame, text='Luk', command=dialog.destroy).pack(anchor='e', pady=(8, 0))
        self.status.set(f'Diagnose færdig for {len(report["episodes"])} episode(r). Se rapportvinduet — ingen backup startet.')

    def stop(self):
        if self.job:
            self.status.set('Stopper download og underprocesser…')
            self.stop_button.state(['disabled'])
            self.job.cancel()

    def open_folder(self):
        try:
            folder = Path(self.output.get()).expanduser().resolve()
            folder.mkdir(parents=True, exist_ok=True)
            process = subprocess.Popen(['xdg-open', str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            threading.Thread(target=process.wait, daemon=True).start()
        except OSError as error:
            self.status.set(f'Mappen kunne ikke åbnes: {error}')

    def close(self):
        if self.job:
            if not self.closing and not messagebox.askyesno('Luk DRTV Backup?',
                    'Stop det aktive job og luk? Delvise downloads bevares.', parent=self.root):
                return
            self.closing = True
            self.subscriptions.close()
            self.close_file_status()
            self.stop()
        else:
            self.subscriptions.close()
            self.close_file_status()
            if self.poll_id:
                self.root.after_cancel(self.poll_id)
            self.root.destroy()


def main():
    os.umask(0o077)
    root = tk.Tk()
    workspace = Path(os.environ.get('TV_BACKUP_WORKSPACE', str(ROOT))).expanduser()
    App(root, workspace=workspace)
    root.mainloop()


if __name__ == '__main__':
    main()
