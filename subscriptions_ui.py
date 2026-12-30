"""Tk subscription controls backed by the shared detached service."""
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk, messagebox


class SubscriptionManager:
    def __init__(self, app):
        self.app = app
        self.db = app.cache / 'subscriptions.sqlite3'
        self.closed = False
        self.dialog = None
        self.last_launch = -float('inf')
        self.timer = app.root.after(1000, self.tick)

    def records(self):
        from subscriptions import list_subscriptions
        return list_subscriptions(self.db)

    def tick(self):
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None
        if self.closed or self.app.closing:
            return
        try:
            rows = self.records()
            self.refresh(rows)
            if not self.app.job and any(row['enabled'] for row in rows) and time.monotonic() - self.last_launch >= 15:
                from subscription_service import ensure_background
                from drtv_gui import ROOT
                import sys
                backend = ROOT / '.venv/bin/python'
                ensure_background(self.db, str(backend) if backend.is_file() else sys.executable)
                self.last_launch = time.monotonic()
        except Exception as error:
            # Never render an exception that could contain a signed source URL.
            self.app.status.set(f'Abonnementer kunne ikke kontrolleres ({type(error).__name__}).')
        finally:
            if not self.closed:
                self.timer = self.app.root.after(1000, self.tick)

    def close(self):
        self.closed = True
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None

    def show(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        dialog = self.dialog = tk.Toplevel(self.app.root)
        dialog.title('TV-abonnementer')
        dialog.transient(self.app.root)
        dialog.geometry('1000x650')
        dialog.minsize(850, 580)
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Abonnementer', style='Title.TLabel').pack(anchor='w')
        ttk.Label(frame, text='Fortsætter i baggrunden efter vinduet lukkes. Kun episoder, der dukker op efter første vellykkede tjek, hentes.',
                  wraplength=950).pack(anchor='w', pady=(4, 10))
        ttk.Label(frame, text='Nye abonnementer bruger gemmested, kvalitet, undertekster og hastighed fra hovedvinduet.',
                  style='Muted.TLabel', wraplength=950).pack(anchor='w')
        self.service_status = tk.StringVar()
        ttk.Label(frame, textvariable=self.service_status, style='Muted.TLabel').pack(anchor='w', pady=(4, 0))
        form = ttk.Frame(frame)
        form.pack(fill='x', pady=10)
        ttk.Label(form, text='TV-link').pack(side='left')
        self.url = tk.StringVar(value=self.app.url.get())
        self.url_entry = ttk.Entry(form, textvariable=self.url)
        self.url_entry.pack(side='left', fill='x', expand=True, padx=8)
        self.add_button = ttk.Button(form, text='Tilføj abonnement', style='Accent.TButton', command=self.add)
        self.add_button.pack(side='left')
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=(0, 10))
        ttk.Label(row, text='Tjek hvert').pack(side='left')
        self.interval = tk.StringVar(value='60')
        self.interval_entry = ttk.Spinbox(row, from_=1, to=10080, width=7, textvariable=self.interval)
        self.interval_entry.pack(side='left', padx=8)
        ttk.Label(row, text='minut (1–10080)').pack(side='left')
        self.interval_button = ttk.Button(row, text='Gem interval for valgt', command=self.save_interval)
        self.interval_button.pack(side='left', padx=12)
        listing = ttk.Frame(frame)
        listing.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(listing, columns=('title', 'interval', 'next', 'status'), show='headings', selectmode='browse', height=5)
        for name, title, width in [('title', 'Serie / link', 280), ('interval', 'Minutter', 70),
                                   ('next', 'Næste tjek', 145), ('status', 'Status', 370)]:
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, minwidth=60, stretch=name in ('title', 'status'))
        scroll = ttk.Scrollbar(listing, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.selected)
        self.detail = tk.StringVar(value='Vælg et abonnement for at se link og gemmested.')
        ttk.Label(frame, textvariable=self.detail, wraplength=950).pack(anchor='w', pady=10)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        self.check_button = ttk.Button(buttons, text='Tjek nu', command=self.check_now)
        self.check_button.pack(side='left')
        self.pause_button = ttk.Button(buttons, text='Pause / genoptag', command=self.toggle)
        self.pause_button.pack(side='left', padx=8)
        self.remove_button = ttk.Button(buttons, text='Fjern abonnement', command=self.remove)
        self.remove_button.pack(side='left')
        ttk.Button(buttons, text='Luk', command=dialog.destroy).pack(side='right')
        self.message = tk.StringVar(value='Pause / genoptag styrer baggrundsjobbet. Fjern sletter aldrig videoer. Computeren skal være tændt.')
        ttk.Label(frame, textvariable=self.message, wraplength=950, style='Muted.TLabel').pack(anchor='w', pady=(10, 0))
        self.widgets = [self.url_entry, self.interval_entry, self.add_button, self.interval_button,
                        self.check_button, self.pause_button, self.remove_button]
        self.rows = {}
        self.refresh(self.records())

    def refresh(self, rows):
        if self.dialog is None or not self.dialog.winfo_exists():
            return
        from subscription_service import service_running
        self.service_status.set('Baggrundsservice: kører' if service_running(self.db) else
                                'Baggrundsservice: ikke startet (startes automatisk for aktive abonnementer)')
        self.rows = {str(row['id']): row for row in rows}
        for identity in self.tree.get_children():
            if identity not in self.rows:
                self.tree.delete(identity)
        for identity, row in self.rows.items():
            when = 'Pauset' if not row['enabled'] else ('Snarest' if row['next_check'] <= time.time() else
                    time.strftime('%d/%m %H:%M', time.localtime(row['next_check'])))
            status = {'waiting': 'Venter', 'checking': 'Kontrollerer / downloader…',
                      'baseline initialized': 'Startliste gemt · overvåger nye episoder',
                      'ok': 'Kontrol fuldført', 'failed': 'Download fejlede · forsøger igen senere',
                      'interrupted': 'Afbrudt · delvise filer bevaret'}.get(row['status'], row['status'])
            if not row['baseline_initialized']:
                status = 'Afventer startkatalog · ' + status
            values = (row['title'] or row['url'], row['interval_minutes'], when, status)
            if self.tree.exists(identity):
                self.tree.item(identity, values=values)
            else:
                self.tree.insert('', 'end', iid=identity, values=values)
        for widget in self.widgets:
            widget.state(['disabled'] if self.app.job else ['!disabled'])

    def current(self):
        selection = self.tree.selection()
        if not selection or selection[0] not in self.rows:
            raise ValueError('Vælg et abonnement i listen.')
        return self.rows[selection[0]]

    def selected(self, *_):
        try:
            row = self.current()
        except ValueError:
            return
        self.interval.set(str(row['interval_minutes']))
        self.detail.set(f"{row['url']}\nGemmested: {row['output']}")

    def apply(self, operation):
        if self.app.job:
            self.message.set('Vent på det aktive job, eller stop det i hovedvinduet først.')
            return
        try:
            operation()
            self.refresh(self.records())
            self.last_launch = -float('inf')
            self.tick()
        except ValueError as error:
            self.message.set(str(error))
        except Exception as error:
            self.message.set(f'Kunne ikke gemme abonnement ({type(error).__name__}).')

    def add(self):
        def operation():
            from drtv_gui import QUALITY_CHOICES, SUBTITLE_MODES
            from subscriptions import add_subscription
            if not self.app.output.get().strip():
                raise ValueError('Vælg et gemmested i hovedvinduet først.')
            options = dict(state=str(self.app.workspace / '.private/browser-state.json'),
                           ffmpeg_location=self.app.ffmpeg.get().strip(),
                           subtitle_mode=SUBTITLE_MODES[self.app.subtitle_label.get()],
                           max_height=QUALITY_CHOICES[self.app.quality_label.get()], **self.app.transfer_values())
            identity = add_subscription(self.db, self.url.get().strip(),
                                        str(Path(self.app.output.get()).expanduser().absolute()),
                                        int(self.interval.get()), options)
            self.refresh(self.records())
            self.tree.selection_set(str(identity))
            self.message.set('Tilmeldt. Første tjek gemmer startkataloget uden at hente gamle episoder.')
        self.apply(operation)

    def save_interval(self):
        def operation():
            from subscriptions import update_subscription
            update_subscription(self.db, self.current()['id'], interval_minutes=int(self.interval.get()))
            self.message.set('Tjekinterval gemt.')
        self.apply(operation)

    def check_now(self):
        def operation():
            from subscriptions import update_subscription
            row = self.current()
            if not row['enabled']:
                raise ValueError('Genoptag abonnementet før et nyt tjek.')
            update_subscription(self.db, row['id'], due_now=True)
            self.message.set('Tjek sat i kø. Resultatet vises her; detaljer findes i .gui/subscriptions.log.')
        self.apply(operation)

    def toggle(self):
        def operation():
            from subscriptions import update_subscription
            row = self.current()
            update_subscription(self.db, row['id'], enabled=not row['enabled'], due_now=not row['enabled'])
            self.message.set('Abonnement pauset.' if row['enabled'] else 'Abonnement genoptaget.')
        self.apply(operation)

    def remove(self):
        def operation():
            from subscriptions import remove_subscription
            row = self.current()
            if messagebox.askyesno('Fjern abonnement?', 'Stop overvågningen? Downloadede filer bevares.', parent=self.dialog or self.app.root):
                remove_subscription(self.db, row['id'])
                self.message.set('Abonnement fjernet. Filerne er bevaret.')
        self.apply(operation)
