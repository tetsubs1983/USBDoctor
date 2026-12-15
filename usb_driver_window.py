"""ドライバー管理ウィンドウ."""
from __future__ import annotations

import datetime as dt
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import usb_core as uc
import usb_drivers as udr

APP = "USB Doctor - ドライバー管理"


class DriverWindow:
    def __init__(self, app, dev: uc.UsbDevice):
        self.app = app
        self.dev = dev
        self.k = app.k
        self.busy = False
        self.cands: list[udr.DriverCandidate] = []
        self.wu: list[dict] = []
        self.win = tk.Toplevel(app.root)
        self.win.title(f"ドライバー管理 — {dev.display_name}")
        w, h = int(1180 * self.k), int(760 * self.k)
        self.win.geometry(f"{w}x{h}")
        self.win.transient(app.root)
        self.var_class = tk.BooleanVar(value=False)
        self.var_backup = tk.BooleanVar(value=True)
        self.var_restore = tk.BooleanVar(value=True)
        self.q: queue.Queue = queue.Queue()  # 別スレッド → 画面スレッド
        self._build()
        self._poll()
        self.reload()

    def _poll(self):
        if not self.win.winfo_exists():
            return
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.win.after(100, self._poll)

    # ------------------------------------------------------------------ UI
    def _build(self):
        f = ttk.Frame(self.win, padding=10)
        f.pack(fill="both", expand=True)
        d = self.dev
        ttk.Label(f, text=d.display_name, font=("Yu Gothic UI", 13, "bold")).pack(anchor="w")
        cur = f"現在のドライバー: {d.manufacturer or d.driver_provider}  ／  {d.driver_provider}  {d.driver_version}" \
              f"  ({d.driver_date})  ／  {d.driver_inf or 'なし'}  ／  サービス: {d.service or 'なし'}"
        ttk.Label(f, text=cur, foreground="#444").pack(anchor="w", pady=(2, 0))
        note = self._note()
        if note:
            ttk.Label(f, text=note, foreground="#a15c00", wraplength=int(1100 * self.k)).pack(anchor="w", pady=(4, 0))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 4))
        ttk.Label(bar, text="この機器に使えるドライバー", font=("Yu Gothic UI", 10, "bold")).pack(side="left")
        ttk.Checkbutton(bar, text="上級: 同じ種類の全ドライバーも表示（対応していない物を強制適用できます）",
                        variable=self.var_class, command=self.reload).pack(side="left", padx=16)
        ttk.Button(bar, text="⟳ 一覧を更新", command=self.reload).pack(side="right")

        tf = ttk.Frame(f)
        tf.pack(fill="both", expand=True)
        cols = ("st", "desc", "prov", "ver", "date", "kind", "match", "inf")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", selectmode="browse", height=9)
        for c, t, w in (("st", "状態", 70), ("desc", "ドライバー名", 280), ("prov", "提供元", 130),
                        ("ver", "バージョン", 120), ("date", "日付", 86), ("kind", "種類", 100),
                        ("match", "一致度", 140), ("inf", "INF", 160)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=int(w * self.k), anchor="w", stretch=(c == "desc"))
        vs = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.tag_configure("cur", background="#e6f4ea", font=("Yu Gothic UI", 10, "bold"))
        self.tree.tag_configure("force", foreground="#a15c00")

        opt = ttk.Frame(f)
        opt.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(opt, text="変更前に現在のドライバーをバックアップ（ドキュメント\\USBDoctor\\DriverBackup）",
                        variable=self.var_backup).pack(side="left")
        ttk.Checkbutton(opt, text="変更前に復元ポイントを作成", variable=self.var_restore).pack(side="left", padx=16)

        b1 = ttk.Frame(f)
        b1.pack(fill="x", pady=(6, 0))
        self.buttons = []
        for text, cmd in (("▶ 選択したドライバーに切り替え", self.act_switch),
                          ("Windows 標準ドライバーに戻す", self.act_inbox),
                          ("現在のドライバーを入れ直す", self.act_reinstall_current),
                          ("INF を指定して適用…", self.act_inf),
                          ("ドライバー フォルダーを追加…", self.act_folder)):
            b = ttk.Button(b1, text=text, command=cmd)
            b.pack(side="left", padx=2)
            self.buttons.append(b)
        b2 = ttk.Frame(f)
        b2.pack(fill="x", pady=(4, 0))
        for text, cmd in (("🌐 Windows Update で探す", self.act_wu_search),
                          ("現在のドライバーをバックアップ", self.act_backup),
                          ("バックアップ フォルダーを開く", self.act_open_backup),
                          ("追加ドライバーを削除（アンインストール）", self.act_delete)):
            b = ttk.Button(b2, text=text, command=cmd)
            b.pack(side="left", padx=2)
            self.buttons.append(b)

        ttk.Label(f, text="Windows Update の候補", font=("Yu Gothic UI", 10, "bold")).pack(anchor="w", pady=(10, 2))
        wf = ttk.Frame(f)
        wf.pack(fill="x")
        wcols = ("title", "prov", "date", "size")
        self.wtree = ttk.Treeview(wf, columns=wcols, show="headings", selectmode="browse", height=3)
        for c, t, w in (("title", "更新", 560), ("prov", "提供元", 160), ("date", "日付", 100), ("size", "サイズ", 80)):
            self.wtree.heading(c, text=t)
            self.wtree.column(c, width=int(w * self.k), anchor="w", stretch=(c == "title"))
        self.wtree.pack(side="left", fill="x", expand=True)
        b = ttk.Button(wf, text="選択した更新をインストール", command=self.act_wu_install)
        b.pack(side="left", padx=6)
        self.buttons.append(b)

        self.log = tk.Text(f, height=7, wrap="word", relief="flat", bg="#1e1f24", fg="#e6e6e6",
                           font=("BIZ UDGothic", 10), padx=8, pady=6)
        self.log.pack(fill="x", pady=(8, 0))
        self.log.configure(state="disabled")

    def _note(self) -> str:
        d = self.dev
        if d.vid == "0000":
            return ("※ この機器は USB の通信段階で失敗しているため（不明な USB デバイス）、ドライバーを変えても直りません。"
                    "メイン画面の「ポートをリセット」やケーブル・ポートの変更を試してください。")
        if not d.present:
            return "※ この機器は現在接続されていません。ドライバーの切り替えは接続中の機器にだけ行えます。"
        if not self.app.admin:
            return "※ ドライバーの変更には管理者権限が必要です（一覧の表示は可能です）。"
        return ""

    # ------------------------------------------------------------------ helpers
    def write(self, msg: str):
        def do():
            if not self.win.winfo_exists():
                return
            self.log.configure(state="normal")
            self.log.insert("end", f"[{dt.datetime.now():%H:%M:%S}] {msg}\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        self.q.put(do)
        self.app.write_log(f"[ドライバー] {msg}")

    def _run(self, title: str, fn, reload_after: bool = True):
        if self.busy:
            return
        self.busy = True
        for b in self.buttons:
            b.state(["disabled"])
        self.win.configure(cursor="watch")
        self.write(f"▶ {title}")

        def work():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self.write(f"エラー: {e}")
            finally:
                self.q.put(done)

        def done():
            self.busy = False
            if not self.win.winfo_exists():
                return
            for b in self.buttons:
                b.state(["!disabled"])
            self.win.configure(cursor="")
            if reload_after:
                self.reload()
                self.app.refresh(quiet=True)

        threading.Thread(target=work, daemon=True).start()

    def _need_admin(self) -> bool:
        if self.app.admin:
            return True
        messagebox.showinfo(APP, "ドライバーの変更には管理者権限が必要です。\nメイン画面の「管理者として再起動」から起動し直してください。",
                            parent=self.win)
        return False

    def selected(self) -> udr.DriverCandidate | None:
        s = self.tree.selection()
        if not s:
            return None
        return self.cands[int(s[0])]

    def reload(self):
        def work():
            try:
                cands = udr.list_drivers(self.dev.instance_id, include_class=self.var_class.get(),
                                         is_hub=self.dev.is_hub)
                err = ""
            except OSError as e:
                cands, err = [], str(e)
            self.q.put(lambda: self._fill(cands, err))
        threading.Thread(target=work, daemon=True).start()

    def _fill(self, cands, err):
        if not self.win.winfo_exists():
            return
        self.cands = cands
        self.tree.delete(*self.tree.get_children())
        if err:
            self.write(f"一覧を取得できません: {err}")
        cur = next((c for c in cands if c.installed), None)
        for i, c in enumerate(cands):
            st = "使用中" if c.installed else ("推奨" if c.best else "")
            if cur and not c.installed and c.provider == cur.provider and c.version_tuple < cur.version_tuple:
                st = "旧版（戻せます）"
            elif cur and not c.installed and c.provider == cur.provider and c.version_tuple > cur.version_tuple:
                st = "新しい版"
            tags = ["cur"] if c.installed else (["force"] if c.match_label.startswith("非対応") else [])
            self.tree.insert("", "end", iid=str(i), tags=tags,
                             values=(st, c.description, c.provider, c.version, c.date, c.kind, c.match_label,
                                     c.inf_name))

    def _pre_change(self):
        """変更前の安全策 (バックアップ・復元ポイント)."""
        if self.var_backup.get() and (self.dev.driver_inf or "").lower().startswith("oem"):
            ok, msg = udr.backup_driver(self.dev.driver_inf, self.dev.display_name)
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
        if self.var_restore.get():
            self.write("  復元ポイントを作成しています…（数十秒かかることがあります）")
            ok, msg = udr.create_restore_point()
            self.write(("  ✔ " if ok else "  ⚠ ") + msg)

    def _after_change(self):
        uc.wait_settle(3.0)
        cur = uc.current_state(self.dev.instance_id)
        if cur:
            self.write(f"  現在: {cur.desc} / {cur.driver_provider} {cur.driver_version} — "
                       + ("正常に動作しています" if cur.present and not cur.problem else uc.problem_text(cur.problem)[0]))
            self.dev = cur
        else:
            self.write("  機器が再列挙されました。一覧を更新してください。")

    # ------------------------------------------------------------------ actions
    def act_switch(self):
        c = self.selected()
        if not c:
            messagebox.showinfo(APP, "一覧から切り替え先のドライバーを選んでください。", parent=self.win)
            return
        if c.installed:
            messagebox.showinfo(APP, "このドライバーは既に使用中です。", parent=self.win)
            return
        if not self.dev.present or not self._need_admin():
            return
        warn = ""
        if c.match_label.startswith("非対応"):
            warn = ("\n\n⚠ このドライバーはこの機器向けではありません（強制適用）。"
                    "機器が動かなくなる可能性があります。その場合は元のドライバーに戻してください。")
        if self.dev.category in ("キーボード", "マウス"):
            warn += "\n\n⚠ キーボード/マウスのドライバーを変更すると、一時的に操作できなくなることがあります。"
        if not messagebox.askyesno(APP, f"「{self.dev.display_name}」のドライバーを\n\n"
                                        f"  {c.description}\n  {c.provider} {c.version} ({c.date})  [{c.inf_name}]\n\n"
                                        f"に切り替えます。{warn}\n\n実行しますか？", parent=self.win):
            return

        def go():
            self._pre_change()
            ok, msg = udr.install_driver(self.dev.instance_id, c, include_class=self.var_class.get())
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
            if ok:
                self._after_change()
        self._run(f"ドライバー切り替え → {c.description} {c.version}", go)

    def act_inbox(self):
        inbox = [c for c in self.cands if c.inbox and not c.installed and not c.match_label.startswith("非対応")]
        if not inbox:
            messagebox.showinfo(APP, "この機器に使える Windows 標準ドライバーは見つかりませんでした"
                                     "（既に標準ドライバーを使用中の場合を含みます）。", parent=self.win)
            return
        best = min(inbox, key=lambda c: c.rank & 0xFFFF)
        idx = self.cands.index(best)
        self.tree.selection_set(str(idx))
        self.act_switch()

    def act_reinstall_current(self):
        cur = next((c for c in self.cands if c.installed), None)
        if not cur:
            messagebox.showinfo(APP, "現在のドライバーが一覧に見つかりません。", parent=self.win)
            return
        if not self.dev.present or not self._need_admin():
            return
        if not messagebox.askyesno(APP, f"現在のドライバー（{cur.description} {cur.version}）を入れ直します。\n"
                                        "設定ファイルの破損などで動かない場合に有効です。\n\n実行しますか？", parent=self.win):
            return

        def go():
            ok, msg = udr.install_driver(self.dev.instance_id, cur)
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
            if ok:
                uc.restart_device(self.dev.instance_id)
                self._after_change()
        self._run("現在のドライバーを入れ直す", go)

    def act_inf(self):
        if not self.dev.present or not self._need_admin():
            return
        path = filedialog.askopenfilename(parent=self.win, title="適用する INF ファイルを選択",
                                          filetypes=[("ドライバー INF", "*.inf")])
        if not path:
            return
        ids = udr.device_ids(self.dev.instance_id)
        if not ids:
            messagebox.showerror(APP, "この機器のハードウェア ID を取得できません。", parent=self.win)
            return
        hwid = ids[0]
        if not messagebox.askyesno(APP, f"{os.path.basename(path)} を\nハードウェア ID「{hwid}」の機器に適用します。\n"
                                        "（INF が対応していない場合は失敗します）\n\n実行しますか？", parent=self.win):
            return

        def go():
            self._pre_change()
            ok, msg = udr.install_inf_for_device(hwid, path)
            if not ok and len(ids) > 1:
                for alt in ids[1:4]:
                    ok, msg = udr.install_inf_for_device(alt, path)
                    if ok:
                        break
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
            if ok:
                self._after_change()
        self._run(f"INF 適用: {os.path.basename(path)}", go)

    def act_folder(self):
        if not self._need_admin():
            return
        path = filedialog.askdirectory(parent=self.win, title="ドライバーのフォルダー（展開済み）を選択")
        if not path:
            return
        if not messagebox.askyesno(APP, f"{path}\nの中の INF をすべてドライバーストアに追加し、合う機器にインストールします。\n\n"
                                        "実行しますか？", parent=self.win):
            return

        def go():
            self._pre_change()
            ok, out = udr.add_driver_folder(path)
            for line in out.splitlines()[-12:]:
                if line.strip():
                    self.write("  " + line.strip())
            self.write("  ✔ 追加しました" if ok else "  ✘ 追加に失敗しました")
            self._after_change()
        self._run("ドライバー フォルダーを追加", go)

    def act_backup(self):
        inf = self.dev.driver_inf
        if not inf:
            messagebox.showinfo(APP, "この機器にはドライバーが入っていません。", parent=self.win)
            return

        def go():
            ok, msg = udr.backup_driver(inf, self.dev.display_name)
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
        self._run("ドライバーのバックアップ", go, reload_after=False)

    def act_open_backup(self):
        os.startfile(udr.backup_dir())

    def act_delete(self):
        inf = self.dev.driver_inf or ""
        if not inf.lower().startswith("oem"):
            messagebox.showinfo(APP, "現在のドライバーは Windows 標準ドライバーのため削除できません。", parent=self.win)
            return
        if not self._need_admin():
            return
        users = [x for x in self.app.devices.values() if x.present and (x.driver_inf or "").lower() == inf.lower()]
        names = "\n".join(f"・{x.display_name}" for x in users[:8])
        if not messagebox.askyesno(APP, f"追加ドライバー {inf}（{self.dev.driver_provider} {self.dev.driver_version}）を"
                                        f"PC から削除します。\n\nこのドライバーを使っている機器（{len(users)} 台）:\n{names}\n\n"
                                        "これらの機器は Windows 標準ドライバーなど別のドライバーに切り替わるか、"
                                        "ドライバーなしになります。\n先にバックアップを取ってから削除します。\n\n実行しますか？",
                                   parent=self.win, icon="warning"):
            return

        def go():
            ok, msg = udr.backup_driver(inf, self.dev.display_name)
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
            if not ok:
                self.write("  バックアップに失敗したため削除を中止しました")
                return
            ok, out = udr.delete_driver_package(inf)
            self.write(("  ✔ 削除しました " if ok else "  ✘ 削除に失敗しました ") + " ".join(out.split())[-200:])
            uc.rescan()
            self._after_change()
        self._run(f"ドライバー削除: {inf}", go)

    def act_wu_search(self):
        ids = udr.device_ids(self.dev.instance_id)
        if not ids:
            messagebox.showinfo(APP, "この機器の ID を取得できません。", parent=self.win)
            return

        def go():
            self.write("  Windows Update に問い合わせています…（1〜数分かかります）")
            ok, res = udr.wu_search()
            if not ok:
                self.write("  ✘ " + str(res))
                return
            match = udr.wu_match(res, ids)
            self.write(f"  PC 全体で {len(res)} 件のドライバー更新があり、この機器向けは {len(match)} 件でした")
            if not match:
                self.write("  この機器向けの新しいドライバーは Windows Update にありません（現在のものが最新か、未配信です）")
            self.wu = match
            self.q.put(self._fill_wu)
        self._run("Windows Update でドライバーを検索", go, reload_after=False)

    def _fill_wu(self):
        self.wtree.delete(*self.wtree.get_children())
        for i, u in enumerate(self.wu):
            self.wtree.insert("", "end", iid=str(i), values=(u.get("Title", ""), u.get("Provider", ""),
                                                             u.get("Date", ""), f"{u.get('SizeMB', '')} MB"))

    def act_wu_install(self):
        s = self.wtree.selection()
        if not s:
            messagebox.showinfo(APP, "先に「Windows Update で探す」を実行し、更新を選んでください。", parent=self.win)
            return
        if not self._need_admin():
            return
        u = self.wu[int(s[0])]
        if not messagebox.askyesno(APP, f"Windows Update から次のドライバーをダウンロードしてインストールします。\n\n"
                                        f"{u.get('Title')}\n{u.get('Provider')}  {u.get('Date')}  {u.get('SizeMB')} MB\n\n"
                                        "実行しますか？", parent=self.win):
            return

        def go():
            self._pre_change()
            ok, msg = udr.wu_install(u.get("UpdateID", ""))
            self.write(("  ✔ " if ok else "  ✘ ") + msg)
            if ok:
                self._after_change()
        self._run("Windows Update からインストール", go)
