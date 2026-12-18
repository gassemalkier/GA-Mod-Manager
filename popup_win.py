"""The small download window. A real window that stays on top of everything, run as its own process."""
import json
import os
import queue
from pathlib import Path
import sys
import threading
import tkinter as tk
import traceback
import urllib.error
import urllib.request
from tkinter import ttk

BG, BLUE, INK, GREY, RED, GREEN = '#faf8f4', '#1e1d1b', '#1e1d1b', '#6f6a61', '#b8302a', '#16744a'
FONT, BOLD = ('Segoe UI', 10), ('Segoe UI', 10, 'bold')


def size(b):
    return '…' if not b else '%.2f MB' % (b / 1048576) if b > 1048576 else '%.2f KB' % (b / 1024)


class Window:
    def __init__(self, base, token, job_id):
        self.base, self.token, self.job_id = base, token, job_id
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.answers = queue.Queue()
        self.state = None
        self.shown = None
        self.question = None
        self.problem = ''
        self.busy = self.polling = self.auto = False
        self.chosen = {'category': '', 'note': ''}
        self.pick = []
        self.native = False
        self.fields = None
        self.centred = self.reported = False
        self.ontop = True
        self.root = r = tk.Tk()
        r.withdraw()
        r.title('GA Mod Manager - new download')
        try:
            r.iconbitmap(str(Path(__file__).resolve().parent / 'GA_logo.ico'))
        except tk.TclError:
            pass
        r.configure(bg=BG)
        r.resizable(False, False)
        style = ttk.Style(r)
        if 'vista' not in style.theme_names():
            style.theme_use('clam')
        self.head = tk.Label(r, text='New mod download', bg=BLUE, fg='white', font=('Segoe UI', 11, 'bold'),
                             anchor='w', padx=16, pady=8)
        self.head.pack(fill='x')
        self.body = tk.Frame(r, bg=BG, padx=16, pady=12)
        self.body.pack(fill='both', expand=True)
        self.label(self.body, 'Loading…').pack(padx=200, pady=40)
        r.protocol('WM_DELETE_WINDOW', r.destroy)
        r.report_callback_exception = self.crashed
        self.show()                      # appear straight away, then fill in
        self.poll()
        self.pump()

    def crashed(self, kind, value, trace):
        print('error: ' + ''.join(traceback.format_exception(kind, value, trace)), flush=True)
        os._exit(1)

    # ---------- talking to the manager ----------
    def call(self, action, extra=None):
        data = json.dumps(dict(extra or {}, job=self.job_id)).encode()
        req = urllib.request.Request(self.base + '/api/' + action, data,
                                     {'X-Token': self.token, 'Content-Type': 'application/json'})
        try:
            with self.opener.open(req, timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                raise RuntimeError(json.loads(e.read())['error'])
            except (ValueError, KeyError):
                raise RuntimeError('Error %d' % e.code)
        except OSError:
            raise RuntimeError('The mod manager is not running any more.')

    def run(self, action, extra, then):
        def work():
            try:
                self.answers.put((then, self.call(action, extra), None))
            except RuntimeError as e:
                self.answers.put((then, None, str(e)))
        threading.Thread(target=work, daemon=True).start()

    def pump(self):
        while not self.answers.empty():
            then, result, error = self.answers.get()
            then(result, error)
            if not self.alive():
                return
        self.root.after(80, self.pump)

    def alive(self):
        try:
            return bool(self.root.winfo_exists())
        except tk.TclError:
            return False

    def poll(self):
        if not self.polling:
            self.polling = True
            self.run('pop-get', {}, self.got)
        self.timer = self.root.after(800, self.poll)

    def got(self, result, error):
        self.polling = False
        if error:
            self.problem = error
            if self.state is None:
                self.clear()
                self.label(self.body, error, RED).pack()
                self.show()
            return
        if not result['job']:
            return self.root.destroy()
        self.state = result
        if self.ontop and not result.get('ontop', True):
            self.ontop = False
            self.root.attributes('-topmost', False)
        self.draw()
        j = result['job']
        if self.auto and j['state'] == 'ready' and not j['installed'] and not result['running'] \
                and not self.question and not self.busy:
            self.auto = False
            self.install(self.chosen)

    # ---------- drawing ----------
    def label(self, parent, text, colour=INK, font=FONT, **kw):
        return tk.Label(parent, text=text, bg=BG, fg=colour, font=font, justify='left', wraplength=620, **kw)

    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.fields = None

    def buttons(self, *items):
        row = tk.Frame(self.body, bg=BG)
        row.pack(pady=(14, 0))
        for text, command, *flags in items:
            primary = 'primary' in flags
            tk.Button(row, text=text, command=command, font=BOLD if primary else FONT, width=17, pady=4,
                      relief='flat', bd=0, cursor='hand2', bg=BLUE if primary else 'white',
                      fg='white' if primary else INK, activebackground='#3a3834' if primary else '#f2eee5',
                      activeforeground='white' if primary else INK, highlightthickness=1,
                      highlightbackground='#e0d9ca', disabledforeground='#9aa2b4',
                      state='disabled' if 'off' in flags else 'normal').pack(side='left', padx=6)

    def form(self):
        s, j = self.state, self.state['job']
        folder = j['source'] == 'folder'
        grid = tk.Frame(self.body, bg=BG)
        grid.pack(fill='x')

        def row(n, name, widget):
            self.label(grid, name, GREY).grid(row=n, column=0, sticky='e', padx=(0, 10), pady=4)
            widget.grid(row=n, column=1, sticky='we', pady=4)

        def fixed(text):
            e = ttk.Entry(grid, width=62, font=FONT)
            e.insert(0, text)
            e.configure(state='readonly')
            return e

        saved = os.path.join(s['folder'], j['file'].replace('/', os.sep)) if j['file'] else s['folder']
        row(0, 'File' if folder else 'Page',
            fixed(saved if folder else 'https://www.nexusmods.com/nomanssky/mods/%s' % j['mod']))
        cat = ttk.Combobox(grid, state='readonly', values=['Automatic'] + s['categories'], font=FONT)
        cat.set(self.chosen['category'] or j.get('category') or 'Automatic')
        row(1, 'Type', cat)
        row(2, 'Save as', fixed(j['file'] if folder else saved))
        row(3, 'Mod', fixed(j['name'] + ('  v' + j['version'] if j['version'] else '')))
        note = tk.Text(grid, height=2, width=62, font=FONT, relief='solid', bd=1, wrap='word')
        note.insert('1.0', self.chosen['note'] or j.get('note', ''))
        row(4, 'My note', note)
        self.label(grid, '📦', GREY, ('Segoe UI Emoji', 26)).grid(row=0, column=2, rowspan=3, padx=(16, 4))
        self.label(grid, size(j['total']), GREY).grid(row=3, column=2, padx=(16, 4))
        self.fields = (cat, note)

    def values(self):
        if self.fields:
            cat, note = self.fields
            value = cat.get()
            self.chosen = {'category': '' if value == 'Automatic' else value, 'note': note.get('1.0', 'end').strip()}
        return dict(self.chosen)

    def draw(self):
        s, j = self.state, self.state['job']
        if j['state'] == 'downloading' and self.shown and self.shown[0] == 'downloading':
            pc = j['done'] * 100 / j['total'] if j['total'] else 0
            self.bar['value'] = pc
            self.progress.configure(text='%d%% · %s of %s · %s/s' % (pc, size(j['done']), size(j['total']),
                                                                    size(j['speed'])))
            return
        key = (j['state'], j['installed'], j['name'], j['file'], j['total'], str(self.question), self.problem,
               s['running'], self.busy)
        if key == self.shown:
            return
        self.values()
        self.shown = key
        self.clear()
        self.head.configure(text='Installed' if j['installed'] else 'Downloading' if j['state'] == 'downloading'
                            else 'New mod file downloaded' if j['source'] == 'folder' else 'New mod download')
        close = ('Close', self.root.destroy)
        q = self.question
        if j['source'] == 'test':
            self.head.configure(text='Test download window')
            self.label(self.body, '✓ It works. This window appears when a mod is caught.', GREEN, BOLD).pack(
                padx=60, pady=16)
            self.label(self.body, 'Nothing was downloaded.').pack()
            self.buttons(('Close', self.drop, 'primary'))
        elif j['installed']:
            self.label(self.body, '✓ %s is installed.' % j['installed'], GREEN, BOLD).pack(pady=8)
            self.label(self.body, 'Open the manager to set its place, then press “Save to game”.').pack()
            self.buttons(close + ('primary',))
        elif self.busy:
            self.label(self.body, 'Installing %s…' % j['name'], INK, BOLD).pack(pady=24, padx=120)
        elif q and q.get('choose'):
            self.label(self.body, 'This download holds several folders. Tick the ones you want.', INK, BOLD).pack()
            ticks = []
            for c in q['choose']:
                v = tk.BooleanVar(master=self.root)
                ticks.append(v)
                tk.Checkbutton(self.body, text='%s   %s' % (c['name'], c.get('where', '')), variable=v, bg=BG,
                               font=FONT, anchor='w').pack(fill='x')

            def picked():
                self.pick = [i for i, v in enumerate(ticks) if v.get()]
                if self.pick:
                    self.question = None
                    self.install(dict(self.chosen, pick=self.pick))
            self.buttons(('Install', picked, 'primary'), ('Cancel', self.root.destroy))
        elif q and q.get('native'):
            self.label(self.body, '%s comes with %s that the mod needs:' % (
                q.get('mod', ''), 'program files' if len(q['native']) > 1 else 'a program file'), INK, BOLD).pack(anchor='w')
            for f in q['native']:
                self.label(self.body, '•  %s (%s): %s' % (f['file'], size(f['size']), 'stays inside the mod folder, loaded by Nozavolochen'
                                                         if f['where'] == 'plugin' else "goes in the game's Binaries folder")).pack(anchor='w')
            self.label(self.body, 'It runs inside the game, so only install it if you trust where you got the mod. '
                                  'You can switch it off or delete it later in the manager (Helper programs).').pack(anchor='w', pady=(6, 0))

            def accept():
                self.question, self.native = None, True
                self.install(dict(self.chosen, pick=self.pick or None, native=True))
            self.buttons(('Install it', accept, 'primary'), ('Cancel', self.root.destroy))
        elif q and q.get('exists'):
            self.label(self.body, '%s is already installed. Replace it?' % ', '.join(q['exists']), INK, BOLD).pack(
                padx=40, pady=(8, 0))
            self.label(self.body, 'The old copy is kept under Undo.').pack()

            def replace():
                self.question = None
                self.install(dict(self.chosen, replace=True, pick=self.pick or None, native=self.native))
            self.buttons(('Replace', replace, 'primary'), ('Keep the old one', self.root.destroy))
        elif j['state'] == 'downloading':
            self.label(self.body, j['name'], INK, BOLD).pack(anchor='w')
            self.bar = ttk.Progressbar(self.body, length=520, maximum=100)
            self.bar.pack(pady=10)
            self.progress = self.label(self.body, 'Starting…')
            self.progress.pack()
            self.buttons(('Cancel', self.cancel))
        elif j['state'] == 'failed':
            self.label(self.body, j['name'], INK, BOLD).pack(padx=100)
            self.label(self.body, j['error'], RED).pack(pady=8)
            if j['mod'] and j['source'] != 'folder':
                self.buttons(('Try again', self.start, 'primary'), close)
            else:
                self.buttons(close)
        else:
            self.form()
            if j['state'] == 'asking':
                self.buttons(('Download Later', self.later), ('Start Download', self.start, 'primary'),
                             ('Cancel', self.drop))
            else:
                self.buttons(('Install Later', self.later),
                             ('Close the game first', None, 'off') if s['running'] else
                             ('Install', lambda: self.install(self.values()), 'primary'), ('Cancel', self.drop))
        if self.problem:
            self.label(self.body, self.problem, RED, BOLD).pack(pady=(10, 0))
        self.show()

    def centre(self):
        r = self.root
        r.update_idletasks()
        r.geometry('+%d+%d' % (max(0, (r.winfo_screenwidth() - r.winfo_reqwidth()) // 2),
                               max(0, (r.winfo_screenheight() - r.winfo_reqheight()) // 3)))

    def show(self):
        """First time: put the window in the middle of the screen, above everything."""
        r = self.root
        if r.state() != 'withdrawn':
            if not self.centred and self.state:
                self.centred = True
                self.centre()
                self.front()
            return
        self.centre()
        r.deiconify()
        r.update()
        print('shown at %s on %dx%d, Tk %s' % (r.winfo_geometry(), r.winfo_screenwidth(), r.winfo_screenheight(),
                                               tk.TkVersion), flush=True)
        self.front()
        r.after(400, self.front)
        r.after(1500, self.front)
        r.bell()

    def front(self):
        r = self.root
        if r.state() == 'iconic':
            r.deiconify()
        r.attributes('-topmost', self.ontop)
        r.lift()
        r.focus_force()
        if os.name == 'nt':
            try:
                import ctypes
                from ctypes import wintypes
                user = ctypes.windll.user32
                user.GetAncestor.restype = wintypes.HWND
                user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
                user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
                user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                user.SetForegroundWindow.argtypes = [wintypes.HWND]
                window = user.GetAncestor(r.winfo_id(), 2)
                user.ShowWindow(window, 9)                                  # restore and show
                user.SetWindowPos(window, wintypes.HWND(-1 if self.ontop else 0), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                ok = user.SetForegroundWindow(window)
                user.IsWindowVisible.argtypes = [wintypes.HWND]
                if not self.reported:
                    self.reported = True
                    print('on top: window %s visible %s foreground %s' % (window, user.IsWindowVisible(window), ok),
                          flush=True)
            except Exception:
                print('front failed: ' + traceback.format_exc(), flush=True)

    # ---------- buttons ----------
    def simple(self, action, extra, close=False):
        def then(_, error):
            if error:
                self.problem = error
                self.auto = False
                if self.state:
                    self.draw()
            elif close:
                self.root.destroy()
        self.problem = ''
        self.run(action, extra, then)

    def later(self):
        self.simple('pop-later', self.values(), close=True)

    def drop(self):
        self.simple('nx-dismiss', {}, close=True)

    def start(self):
        self.auto = True
        self.simple('pop-start', self.values())

    def cancel(self):
        self.auto = False
        self.simple('nx-cancel', {})

    def install(self, extra):
        if self.busy:
            return
        self.busy, self.problem = True, ''
        self.draw()

        def then(result, error):
            self.busy = False
            if error:
                self.problem = error
            self.question = None if error or 'installed' in result else result
            self.shown = None
            if self.state:
                self.draw()
        self.run('pop-install', extra, then)


def main():
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    try:
        window = Window(sys.argv[1], os.environ['NMSMM_TOKEN'], sys.argv[2])
        window.root.mainloop()
    except Exception:
        print('error: ' + traceback.format_exc(), flush=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
