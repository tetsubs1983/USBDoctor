"""USB Doctor - USB 機器の状態表示と認識トラブルの修復ツール."""
from __future__ import annotations

import ctypes
import datetime as dt
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import usb_classify as ucl
import usb_core as uc
import usb_diag as udg
import usb_driver_window as udw
import usb_info as ui
import usb_port_tiles as upt
import usb_port_window as upw
import usb_repair as ur
import usb_vendors as uv

APP = "USB Doctor"
VERSION = "2.3.0"


def load_devices(include_phantom: bool = True) -> dict[str, uc.UsbDevice]:
    devs = uc.enumerate_usb(include_phantom=include_phantom)
    try:
        ui.collect(devs)
    except Exception:  # noqa: BLE001  ハブ情報が取れなくても一覧は出す
        pass
    ucl.classify_all(devs)
    return devs


def yn(v) -> str:
    return "" if v is None else ("はい" if v else "いいえ")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass


def fmt_time(t: dt.datetime | None) -> str:
    return t.strftime("%Y-%m-%d %H:%M") if t else ""


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.admin = uc.is_admin()
        root.title(f"{APP} {VERSION}" + ("  [管理者]" if self.admin else ""))
        self.k = max(1.0, root.winfo_fpixels("1i") / 96.0)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(int(1320 * self.k), sw - 40), min(int(860 * self.k), sh - 80)
        root.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        root.minsize(int(980 * self.k), int(620 * self.k))

        self.devices: dict[str, uc.UsbDevice] = {}
        self.prev_present: dict[str, str] | None = None
        self.sig = None
        self.busy = False
        self.logq: queue.Queue = queue.Queue()
        self.uiq: queue.Queue = queue.Queue()  # 別スレッド → 画面スレッドへの処理依頼
        self.opened: set[str] = set()
        self.first_build = True

        self.var_phantom = tk.BooleanVar(value=False)
        self.var_problem = tk.BooleanVar(value=False)
        self.var_auto = tk.BooleanVar(value=True)
        self.var_children = tk.BooleanVar(value=False)
        self.var_search = tk.StringVar()
        self.var_cat = tk.StringVar(value="すべて")
        self.var_view = tk.StringVar(value="port")

        self._style()
        self._build()
        self.refresh()
        self.root.after(150, self._drain_log)
        self.root.after(2000, self._auto_tick)

    # ------------------------------------------------------------ UI
    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("vista")
        except tk.TclError:
            pass
        base = ("Yu Gothic UI", 10)
        self.root.option_add("*Font", base)
        s.configure(".", font=base)
        s.configure("Treeview", rowheight=int(24 * self.k), font=base)
        s.configure("Treeview.Heading", font=("Yu Gothic UI", 10, "bold"))
        s.configure("Title.TLabel", font=("Yu Gothic UI", 15, "bold"))
        s.configure("Sum.TLabel", font=("Yu Gothic UI", 11))
        s.configure("Bad.TLabel", font=("Yu Gothic UI", 11, "bold"), foreground="#c62828")
        s.configure("Good.TLabel", font=("Yu Gothic UI", 11, "bold"), foreground="#2e7d32")
        s.configure("Accent.TButton", font=("Yu Gothic UI", 10, "bold"))

    def _build(self):
        r = self.root
        top = ttk.Frame(r, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Label(top, text="USB Doctor", style="Title.TLabel").pack(side="left")
        self.lbl_sum = ttk.Label(top, text="", style="Sum.TLabel")
        self.lbl_sum.pack(side="left", padx=18)
        self.lbl_bad = ttk.Label(top, text="", style="Bad.TLabel")
        self.lbl_bad.pack(side="left")
        if not self.admin:
            ttk.Button(top, text="🛡 管理者として再起動（修復に必要）", command=self.relaunch_admin).pack(side="right")
        else:
            ttk.Label(top, text="🛡 管理者権限で実行中", foreground="#2e7d32").pack(side="right")

        bar = ttk.Frame(r, padding=(12, 2, 12, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="⟳ 更新", command=self.refresh).pack(side="left")
        vf = ttk.Frame(bar)
        vf.pack(side="left", padx=(12, 4))
        ttk.Radiobutton(vf, text="☰ 一覧", value="list", variable=self.var_view, style="Toolbutton",
                        command=self.switch_view).pack(side="left")
        ttk.Radiobutton(vf, text="🔌 ポート図", value="port", variable=self.var_view, style="Toolbutton",
                        command=self.switch_view).pack(side="left")
        ttk.Checkbutton(bar, text="自動更新", variable=self.var_auto).pack(side="left", padx=(10, 0))
        self.list_opts_anchor = ttk.Checkbutton(bar, text="問題のある機器のみ", variable=self.var_problem,
                                                command=self.rebuild)
        self.list_opts_anchor.pack(side="left", padx=(10, 0))
        self.list_opts = ttk.Frame(bar)   # 一覧表示のときだけ出す設定
        self.list_opts.pack(side="left")
        ttk.Checkbutton(self.list_opts, text="未接続も表示", variable=self.var_phantom, command=self.rebuild).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(self.list_opts, text="サブデバイスも表示", variable=self.var_children, command=self.rebuild).pack(side="left", padx=(10, 0))
        ttk.Label(bar, text="種類:").pack(side="left", padx=(18, 4))
        self.cmb_cat = ttk.Combobox(bar, textvariable=self.var_cat, width=14, state="readonly", values=["すべて"])
        self.cmb_cat.pack(side="left")
        self.cmb_cat.bind("<<ComboboxSelected>>", lambda e: self.rebuild())
        ttk.Label(bar, text="検索:").pack(side="left", padx=(12, 4))
        ent = ttk.Entry(bar, textvariable=self.var_search, width=20)
        ent.pack(side="left")
        self.var_search.trace_add("write", lambda *_: self.rebuild())

        main = ttk.PanedWindow(r, orient="vertical")
        main.pack(fill="both", expand=True, padx=12)

        upper = ttk.PanedWindow(main, orient="horizontal")
        main.add(upper, weight=4)

        self.left = ttk.Frame(upper)
        upper.add(self.left, weight=3)
        tf = ttk.Frame(self.left)
        self.list_frame = tf
        tf.pack(fill="both", expand=True)
        cols = ("state", "cat", "vendor", "speed", "vidpid", "loc", "arrival")
        self.tree = ttk.Treeview(tf, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="デバイス")
        for c, t, w in (("state", "状態", 60), ("cat", "種類", 100), ("vendor", "メーカー", 120),
                        ("speed", "速度", 52), ("vidpid", "VID:PID", 78),
                        ("loc", "接続場所", 108), ("arrival", "最終接続", 112)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=int(w * self.k), stretch=False, anchor="w")
        self.tree.column("#0", width=int(360 * self.k), stretch=True)
        vs = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.tag_configure("error", background="#ffe1e1", foreground="#b71c1c")
        self.tree.tag_configure("disabled", background="#fff1d6", foreground="#8a5300")
        self.tree.tag_configure("phantom", foreground="#9a9a9a")
        self.tree.tag_configure("warn", background="#fff9d9")
        self.tree.tag_configure("ctrl", font=("Yu Gothic UI", 10, "bold"))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<<TreeviewOpen>>", lambda e: self.opened.add(self.tree.focus()))
        self.tree.bind("<<TreeviewClose>>", lambda e: self.opened.discard(self.tree.focus()))
        self.tree.bind("<Button-3>", self._context)
        self.ports = upt.PortTileView(self.left, self)

        df = ttk.Frame(upper)
        ttk.Label(df, text="詳細情報", font=("Yu Gothic UI", 10, "bold")).pack(anchor="w")
        self.detail = tk.Text(df, wrap="char", width=46, relief="flat", bg="#f7f7f9", padx=10, pady=8,
                              font=("Yu Gothic UI", 10))
        self.detail.pack(fill="both", expand=True)
        self.detail.tag_configure("h", font=("Yu Gothic UI", 12, "bold"))
        self.detail.tag_configure("k", foreground="#666")
        self.detail.tag_configure("bad", foreground="#c62828", font=("Yu Gothic UI", 10, "bold"))
        self.detail.tag_configure("good", foreground="#2e7d32", font=("Yu Gothic UI", 10, "bold"))
        self.detail.tag_configure("hint", foreground="#1a4f8b")
        self.detail.tag_configure("cat", font=("Yu Gothic UI", 11, "bold"), foreground="#1a4f8b")
        self.detail.tag_configure("sec", font=("Yu Gothic UI", 10, "bold"), foreground="#333",
                                  spacing1=8, spacing3=2)
        self.detail.tag_configure("warn", foreground="#a15c00")
        self.detail.configure(state="disabled")
        upper.add(df, weight=2)

        lower = ttk.Frame(main)
        main.add(lower, weight=1)

        acts = ttk.Frame(lower, padding=(0, 6, 0, 4))
        acts.pack(fill="x")
        self.sel_buttons = []

        def btn(parent, text, cmd, accent=False):
            b = ttk.Button(parent, text=text, command=cmd, style="Accent.TButton") if accent else \
                ttk.Button(parent, text=text, command=cmd)
            b.pack(side="left", padx=2)
            self.sel_buttons.append(b)
            return b

        def menubtn(parent, text, menu):
            b = ttk.Menubutton(parent, text=text, menu=menu)
            b.pack(side="left", padx=2)
            self.sel_buttons.append(b)
            return b

        g1 = ttk.LabelFrame(acts, text="選択した機器", padding=6)
        g1.pack(side="left", fill="y")
        btn(g1, "🔧 自動修復", self.act_repair_selected, True)
        btn(g1, "🧩 ドライバー管理", self.act_drivers)
        btn(g1, "📜 履歴から診断", self.act_history)
        self.menu_ops = tk.Menu(self.root, tearoff=0)
        self._fill_device_ops(self.menu_ops)
        menubtn(g1, "その他の操作", self.menu_ops)

        g2 = ttk.LabelFrame(acts, text="PC 全体", padding=6)
        g2.pack(side="left", fill="y", padx=(10, 0))
        btn(g2, "🩺 問題のある機器をまとめて修復", self.act_repair_all, True)
        btn(g2, "ハードウェア再スキャン", self.act_rescan)
        tools = tk.Menu(self.root, tearoff=0)
        tools.add_command(label="🌐 ドライバー更新を確認（Windows Update）", command=self.act_wu_all)
        tools.add_command(label="未接続機器の登録を整理", command=self.act_clean)
        tools.add_command(label="省電力設定（セレクティブサスペンド）", command=self.act_suspend)
        tools.add_separator()
        tools.add_command(label="製品名データを更新", command=self.update_ids)
        tools.add_command(label="レポートを保存…", command=self.save_report)
        tools.add_separator()
        tools.add_command(label="ログを消去", command=lambda: self._set_text(self.log, ""))
        menubtn(g2, "ツール", tools)

        lf = ttk.Frame(lower)
        lf.pack(fill="both", expand=True, pady=(0, 10))
        self.log = tk.Text(lf, height=8, wrap="word", relief="flat", bg="#1e1f24", fg="#e6e6e6",
                           insertbackground="#fff", font=("BIZ UDGothic", 10), padx=8, pady=6)
        ls = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=ls.set, state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        ls.pack(side="right", fill="y")

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="🔧 自動修復", command=self.act_repair_selected)
        self.menu.add_command(label="🧩 ドライバー管理…", command=self.act_drivers)
        self.menu.add_command(label="📜 履歴から診断", command=self.act_history)
        self.menu.add_separator()
        self._fill_device_ops(self.menu)

        # 起動時はポート図を表示
        self.switch_view()

    def _fill_device_ops(self, m: tk.Menu):
        m.add_command(label="再起動", command=self.act_restart)
        m.add_command(label="ポートをリセット（抜き差しと同じ）", command=self.act_cycle_port)
        m.add_command(label="無効→有効", command=self.act_cycle)
        m.add_command(label="削除して再検出", command=self.act_reinstall)
        m.add_command(label="接続先ハブを再起動", command=self.act_parent)
        m.add_separator()
        m.add_command(label="省電力で切らないようにする", command=self.act_power_off)
        m.add_command(label="省電力の設定を元に戻す", command=self.act_power_on)
        m.add_separator()
        m.add_command(label="🗺 画像上でこの機器の端子を表示", command=lambda: self.act_portmap(self._sel_dev()))
        m.add_command(label="インスタンス ID をコピー", command=lambda: self._copy("id"))
        m.add_command(label="詳細をコピー", command=lambda: self._copy("detail"))

    # ------------------------------------------------------------ data
    def refresh(self, quiet: bool = False):
        def work():
            try:
                devs = load_devices(include_phantom=True)
            except Exception as e:  # noqa: BLE001
                self.logq.put(f"情報取得エラー: {e}")
                return
            self.uiq.put(lambda: self._apply(devs, quiet))
        threading.Thread(target=work, daemon=True).start()

    def _apply(self, devs: dict[str, uc.UsbDevice], quiet: bool):
        present = {k: d.display_name for k, d in devs.items() if d.present and k.startswith("USB\\") and "&MI_" not in k}
        if self.prev_present is not None:
            for k in present.keys() - self.prev_present.keys():
                self.write_log(f"🔌 接続されました: {present[k]}")
            for k in self.prev_present.keys() - present.keys():
                self.write_log(f"⏏ 取り外されました: {self.prev_present[k]}")
            newly_bad = [d for k, d in devs.items() if d.has_problem and
                         (k not in self.devices or not self.devices[k].has_problem)]
            for d in newly_bad:
                self.write_log(f"⚠ 問題が発生: {d.display_name} — {uc.problem_text(d.problem)[0]}")
        else:
            bad = [d for d in devs.values() if d.has_problem]
            if bad:
                self.write_log(f"⚠ 問題のある機器が {len(bad)} 台あります。選択して「自動修復」を押すか、"
                               "「問題のある機器をまとめて修復」を実行してください。")
                for d in bad:
                    self.write_log(f"   ・{d.display_name} — {uc.problem_text(d.problem)[0]}")
            else:
                self.write_log("✔ 問題のある USB 機器はありません。")
            self.devices = devs
            for d in devs.values():
                if d.present and not d.problem:
                    for w in self._warnings(d):
                        self.write_log(f"ℹ {d.display_name}: {w}")
        first = self.prev_present is None
        cats = sorted({d.category for d in devs.values() if d.category and d.category != "サブ機能"})
        self.cmb_cat.configure(values=["すべて"] + cats)
        self.prev_present = present
        self.devices = devs
        try:
            self.sig = uc.signature()
        except Exception:
            pass
        self.rebuild()
        if self.var_view.get() == "port":
            self.ports.update(devs)
        if first:
            bad = [k for k, d in devs.items() if d.has_problem and self.tree.exists(k)]
            if bad:
                self.ports.pending_focus = devs[bad[0]]
                self.tree.selection_set(bad[0])
                self.tree.see(bad[0])

    def _is_top_device(self, d: uc.UsbDevice) -> bool:
        k = d.instance_id.upper()
        return k.startswith("USB\\") and "&MI_" not in k or d.is_controller

    def rebuild(self):
        devs = self.devices
        tree = self.tree
        sel = tree.selection()
        sel = sel[0] if sel else None
        if not self.first_build:
            self.opened = {i for i in self._all_items() if tree.item(i, "open")}
        tree.delete(*tree.get_children())

        show_ph = self.var_phantom.get()
        only_bad = self.var_problem.get()
        show_sub = self.var_children.get()
        q = self.var_search.get().strip().lower()

        def visible_base(d: uc.UsbDevice) -> bool:
            if not d.present and not show_ph:
                return False
            if not show_sub and not self._is_top_device(d) and not d.has_problem:
                return False
            return True

        cat = self.var_cat.get()

        def matches(d: uc.UsbDevice) -> bool:
            if only_bad and not d.has_problem:
                return False
            if cat and cat != "すべて" and d.category != cat:
                return False
            if q:
                hay = " ".join((d.display_name, d.instance_id, d.vidpid, d.cls, d.manufacturer, d.category,
                                d.category_detail, d.vendor_name, d.product_name)).lower()
                if q not in hay:
                    return False
            return True

        # 表示する集合 = 条件一致 + その祖先
        show: set[str] = set()
        for k, d in devs.items():
            if visible_base(d) and matches(d):
                cur = k
                guard = 0
                while cur in devs and cur not in show and guard < 30:
                    show.add(cur)
                    cur = devs[cur].parent.upper()
                    guard += 1

        def sort_key(k: str):
            d = devs[k]
            return (0 if d.is_controller else 1, 0 if d.present else 1, d.location or "~", d.display_name)

        children: dict[str, list[str]] = {}
        for k in show:
            p = devs[k].parent.upper()
            children.setdefault(p if p in show else "", []).append(k)

        def insert(parent_item: str, k: str):
            d = devs[k]
            tags = []
            if d.is_controller:
                tags.append("ctrl")
            if not d.present:
                tags.append("phantom")
            elif d.problem == 22:
                tags.append("disabled")
            elif d.problem:
                tags.append("error")
            state = d.state_label
            if d.present and not d.problem and self._warnings(d):
                tags.append("warn")
                state = "注意"
            icon = self._icon(d)
            loc = self._pretty_loc(d.location) if d.location.startswith("Port_") else ""
            open_ = self.first_build or k in self.opened or bool(q) or only_bad or (cat != "すべて")
            cat_label = d.category_detail if d.category == "サブ機能" else d.category
            vendor = d.vendor_name.split(" (")[0] if d.vendor_name else (
                d.usb.manufacturer if d.usb else "")
            speed = d.usb.speed_short if d.usb and d.usb.conn_status == 1 else ""
            tree.insert(parent_item, "end", iid=k, text=f"{icon} {d.display_name}",
                        values=(state, cat_label, vendor, speed, d.vidpid, loc, fmt_time(d.last_arrival)),
                        tags=tags, open=open_)
            for c in sorted(children.get(k, []), key=sort_key):
                insert(k, c)

        for k in sorted(children.get("", []), key=sort_key):
            insert("", k)
        self.first_build = False

        if sel and tree.exists(sel):
            tree.selection_set(sel)
            tree.see(sel)
        self._update_summary()
        if self.var_view.get() == "port":
            self.ports.draw()
        self.show_detail()

    def switch_view(self):
        if self.var_view.get() == "port":
            d = self.selected_in_list()
            self.list_opts.pack_forget()
            self.list_frame.pack_forget()
            self.ports.frame.pack(fill="both", expand=True)
            self.ports.update(self.devices)
            self.ports.focus_device(d)
        else:
            dev = self.ports.sel_dev
            self.ports.frame.pack_forget()
            self.list_opts.pack(side="left", after=self.list_opts_anchor)
            self.list_frame.pack(fill="both", expand=True)
            if dev and self.tree.exists(dev):
                self.tree.selection_set(dev)
                self.tree.see(dev)
        self.show_detail()

    @staticmethod
    def _pretty_loc(loc: str) -> str:
        try:
            p, h = loc.split(".")
            return f"ハブ{int(h.split('#')[1])} / ポート{int(p.split('#')[1])}"
        except Exception:
            return loc

    @staticmethod
    def _icon(d: uc.UsbDevice) -> str:
        if d.present and d.problem == 22:
            return "⛔"
        if d.present and d.problem:
            return "⚠"
        return ucl.ICONS.get(d.category, "●")

    def _all_items(self, parent=""):
        for i in self.tree.get_children(parent):
            yield i
            yield from self._all_items(i)

    def _update_summary(self):
        devs = self.devices.values()
        top = [d for d in devs if d.present and d.instance_id.upper().startswith("USB\\")
               and "&MI_" not in d.instance_id.upper() and not d.is_hub]
        hubs = [d for d in devs if d.present and d.is_hub]
        bad = [d for d in devs if d.has_problem]
        ph = [d for d in devs if not d.present]
        self.lbl_sum.configure(text=f"接続中の USB 機器 {len(top)} 台 ・ ハブ {len(hubs)} 個 ・ 過去の機器 {len(ph)} 件")
        if bad:
            self.lbl_bad.configure(text=f"⚠ 問題あり {len(bad)} 台", style="Bad.TLabel")
        else:
            self.lbl_bad.configure(text="✔ すべて正常", style="Good.TLabel")

    def selected(self) -> uc.UsbDevice | None:
        if self.var_view.get() == "port":
            return self.devices.get(self.ports.sel_dev) if self.ports.sel_dev else None
        return self.selected_in_list()

    def selected_in_list(self) -> uc.UsbDevice | None:
        s = self.tree.selection()
        if not s:
            return None
        return self.devices.get(s[0])

    def show_detail(self):
        d = self.selected()
        t = self.detail
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not d and self.var_view.get() == "port":
            self.ports.render_detail(t)
            t.configure(state="disabled")
            return
        if not d:
            t.insert("end", "左の一覧から機器を選択すると詳細が表示されます。\n\n", "k")
            t.insert("end", "使い方\n", "h")
            t.insert("end", "・赤い行が「認識に問題がある機器」です。\n"
                            "・選択して「🔧 自動修復」を押すと、症状に合った方法を影響の小さい順に試し、直った時点で止めます。\n"
                            "・再起動やポートのリセットなど個別の操作は「その他の操作」または右クリックから選べます。\n"
                            "・挿しているのに一覧に出てこない場合は「ハードウェア再スキャン」、"
                            "それでも出なければ「未接続も表示」をオンにして古い登録を確認・整理してください。\n")
            t.configure(state="disabled")
            return
        if self.var_view.get() == "port":
            c = self.ports.selected_conn()
            if c:
                t.insert("end", f"🔌 端子 #{c.number}" + (f"「{c.label}」" if c.label else "") +
                         f"（{c.kind}）につながっている機器 — タイルの見出しを押すと端子全体の状態に戻ります\n", "k")
        t.insert("end", d.display_name + "\n", "h")
        icon = ucl.ICONS.get(d.category, "●")
        t.insert("end", f"{icon} {d.category}", "cat")
        if d.category_detail:
            t.insert("end", f" — {d.category_detail}", "cat")
        t.insert("end", "\n")

        # 状態
        if not d.present:
            t.insert("end", "● 未接続（過去に接続された機器）\n", "k")
        elif d.problem:
            title, hint = uc.problem_text(d.problem)
            t.insert("end", f"● {title}\n", "bad")
            r = d.unknown_reason()
            if r:
                t.insert("end", f"  原因: 機器との通信で「{r}」\n", "bad")
            t.insert("end", f"  対処: {hint}\n", "hint")
        else:
            t.insert("end", "● 正常に動作しています\n", "good")
        for w in self._warnings(d):
            t.insert("end", f"⚠ {w}\n", "warn")
        if d.has_problem:
            kind = ur.diagnose(d)
            t.insert("end", "診断と修復の進め方\n", "sec")
            t.insert("end", f"{ur.DIAG_TEXT[kind]}\n", "hint")
            t.insert("end", "「🔧 自動修復」は次の順に試します:\n", "k")
            for i, (label, _) in enumerate(ur.plan(d), 1):
                t.insert("end", f"  {i}. {label}\n")
            if kind in ("driver", "stopped"):
                t.insert("end", "ドライバーが原因の場合は「🧩 ドライバー管理」で別の版・標準ドライバーに切り替えられます。\n", "k")
            elif kind == "enum":
                t.insert("end", "この状態はドライバーでは直りません（機器が応答していない段階のため）。\n", "k")

        def sec(title: str, rows: list[tuple[str, str]]):
            rows = [(k, v) for k, v in rows if v not in ("", None)]
            if not rows:
                return
            t.insert("end", f"{title}\n", "sec")
            for k, v in rows:
                t.insert("end", f"{k}: ", "k")
                t.insert("end", f"{v}\n")

        u = d.usb
        if d.vid == "0000":
            hist = ui.port_history(self.devices, d)
            t.insert("end", "このポートに以前つながっていた機器\n", "sec")
            if hist:
                t.insert("end", "（今つながっている機器は、これと同じものかもしれません）\n", "k")
                for h in hist[:5]:
                    t.insert("end", f"  ・{h.display_name}  [{h.category}]  最終接続 {fmt_time(h.last_arrival)}\n")
            else:
                t.insert("end", "  記録がありません\n", "k")

        sec("機器が報告している情報", [
            ("メーカー (VID 登録)", d.vendor_name),
            ("機器上のメーカー名", u.manufacturer if u else ""),
            ("製品名", (u.product if u else "") or d.bus_desc),
            ("製品名 (ID 一覧)", d.product_name),
            ("シリアル番号", u.serial if u else ""),
            ("VID / PID", d.vidpid),
            ("製品リビジョン", f"{u.bcd_device >> 8:x}.{u.bcd_device & 0xFF:02x}" if u and u.vid else ""),
            ("対応規格", u.usb_version if u else ""),
            ("動作速度", u.speed_label if u and u.conn_status == 1 else ""),
            ("検出された信号速度", (u.speed_label + "  ※この速度で通信しようとして失敗")
             if u and u.conn_status not in (1, -1) and u.speed >= 0 else ""),
            ("最大消費電力 (申告)", (f"{u.max_power_ma} mA" + ("（USB からはほぼ給電を受けない）"
                                                              if u.max_power_ma == 0 and u.self_powered else ""))
             if u and u.config_ok else ""),
            ("給電方式", ("セルフパワー (自前の電源)" if u.self_powered else "バスパワー (USB から給電)")
             if u and u.self_powered is not None else ""),
            ("リモートウェイクアップ", yn(u.remote_wakeup) if u and u.config_ok else ""),
            ("デバイス クラス", ui.CLASS_NAMES.get(u.dev_class, f"0x{u.dev_class:02X}") if u and u.vid else ""),
        ])
        if u and u.interfaces:
            t.insert("end", f"機能 (インターフェース) 構成 — {len(u.unique_ifaces)} 個\n", "sec")
            for i in u.unique_ifaces:
                extra = []
                if i.channels_in:
                    extra.append(f"入力 {i.channels_in}ch")
                if i.channels_out:
                    extra.append(f"出力 {i.channels_out}ch")
                s = f"  #{i.number} {i.label}"
                if extra:
                    s += "  (" + " / ".join(extra) + ")"
                if i.string:
                    s += f"  「{i.string}」"
                t.insert("end", s + "\n")
        if d.is_hub and d.present:
            sec("ハブの情報", [
                ("ポート数", f"{d.hub_ports}" if d.hub_ports else ""),
                ("種類", "USB 3.x" if d.hub_usb3 else "USB 2.0 / 1.1" if d.hub_usb3 is False else ""),
                ("接続中の機器", f"{self._child_count(d)} 台"),
                ("配下の消費電力 (申告合計)", f"{self._child_power(d)} mA" if self._child_power(d) else ""),
            ])

        parent = self.devices.get(d.parent.upper())
        if u:
            cs_label, cs_hint = ui.CONN_STATUS.get(u.conn_status, (str(u.conn_status), ""))
            ptype = []
            if u.port_type_c:
                ptype.append("USB Type-C")
            if u.port_user_connectable is False:
                ptype.append("PC 内部 (マザーボード上のヘッダー等)")
            elif u.port_user_connectable:
                ptype.append("外部ポート")
            sec("接続ポート", [
                ("場所", self._pretty_loc(d.location) if d.location.startswith("Port_") else d.location),
                ("接続先", parent.display_name if parent else d.parent),
                ("ポートの種類", " ・ ".join(ptype)),
                ("ポートの状態", cs_label + (f" — {cs_hint}" if cs_hint and u.conn_status != 1 else "")),
                ("USB アドレス", str(u.address) if u.address else ""),
            ])
        else:
            sec("接続ポート", [
                ("場所", self._pretty_loc(d.location) if d.location.startswith("Port_") else d.location),
                ("接続先", parent.display_name if parent else d.parent),
            ])

        sec("Windows 上の情報", [
            ("デバイス クラス", d.cls), ("製造元 (ドライバー)", d.manufacturer),
            ("ドライバー", d.service), ("提供元", d.driver_provider),
            ("バージョン", f"{d.driver_version}  ({d.driver_date})" if d.driver_version else ""),
            ("INF", d.driver_inf),
            ("最終接続", fmt_time(d.last_arrival)), ("最終取り外し", fmt_time(d.last_removal)),
            ("問題ステータス", f"0x{d.problem_status:08X}" if d.problem_status else ""),
            ("インスタンス ID", d.instance_id),
        ])
        kids = [x for x in self.devices.values() if x.parent.upper() == d.instance_id.upper() and x.present]
        if kids:
            t.insert("end", f"配下の機器・機能 ({len(kids)})\n", "sec")
            for x in kids[:40]:
                det = x.category_detail if x.category == "サブ機能" else x.category
                t.insert("end", f"  ・{x.display_name}  [{det}]\n")
        t.configure(state="disabled")

    def _child_count(self, d: uc.UsbDevice) -> int:
        k = d.instance_id.upper()
        return sum(1 for x in self.devices.values() if x.parent.upper() == k and x.present
                   and x.instance_id.upper().startswith("USB\\"))

    def _child_power(self, d: uc.UsbDevice) -> int:
        k = d.instance_id.upper()
        return sum(x.usb.max_power_ma for x in self.devices.values()
                   if x.parent.upper() == k and x.present and x.usb and x.usb.config_ok)

    def _warnings(self, d: uc.UsbDevice) -> list[str]:
        """正常動作でも気をつけたい点 (速度低下・電力不足リスク)."""
        out = []
        u = d.usb
        if not d.present or not u:
            return out
        if u.speed_warning and not d.is_hub:  # USB3 ハブの USB2 側は正常な構成なので除外
            out.append(u.speed_warning)
        if u.conn_status not in (0, 1, -1):
            lab, hint = ui.CONN_STATUS.get(u.conn_status, ("", ""))
            out.append(f"ポートの状態: {lab}。{hint}")
        parent = self.devices.get(d.parent.upper())
        if parent and parent.is_hub and parent.usb and parent.usb.self_powered is False and u.max_power_ma > 100:
            out.append(f"バスパワー (電源なし) のハブに {u.max_power_ma} mA の機器が繋がっています。"
                       "動作が不安定なら電源付きハブか PC 本体のポートへ。")
        if d.is_hub and u.self_powered is False:
            tot = self._child_power(d)
            if tot > 500:
                out.append(f"バスパワー ハブの配下で合計 {tot} mA を申告しています（目安上限 500〜900 mA）。")
        return out

    def _auto_tick(self):
        try:
            if self.var_auto.get() and not self.busy:
                s = uc.signature()
                if self.sig is not None and s != self.sig:
                    self.sig = s
                    self.refresh(quiet=True)
        finally:
            self.root.after(2000, self._auto_tick)

    # ------------------------------------------------------------ log
    def write_log(self, msg: str):
        self.logq.put(msg)

    def _drain_log(self):
        try:
            while True:
                msg = self.logq.get_nowait()
                stamp = dt.datetime.now().strftime("%H:%M:%S")
                self.log.configure(state="normal")
                self.log.insert("end", (f"[{stamp}] {msg}" if msg else "") + "\n")
                self.log.see("end")
                self.log.configure(state="disabled")
        except queue.Empty:
            pass
        try:
            while True:
                self.uiq.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(150, self._drain_log)

    @staticmethod
    def _set_text(w: tk.Text, s: str):
        w.configure(state="normal")
        w.delete("1.0", "end")
        w.insert("end", s)
        w.configure(state="disabled")

    # ------------------------------------------------------------ actions
    def _need_admin(self) -> bool:
        if self.admin:
            return True
        if messagebox.askyesno(APP, "この操作には管理者権限が必要です。\n管理者として再起動しますか？"):
            self.relaunch_admin()
        return False

    def _need_sel(self) -> uc.UsbDevice | None:
        d = self.selected()
        if not d:
            messagebox.showinfo(APP, "一覧から対象の機器を選択してください。")
            return None
        return d

    def _run(self, title: str, fn, refresh_after: bool = True):
        if self.busy:
            messagebox.showinfo(APP, "別の処理を実行中です。終わるまでお待ちください。")
            return
        self.busy = True
        for b in self.sel_buttons:
            b.state(["disabled"])
        self.root.configure(cursor="watch")
        self.write_log(f"▶ {title}")

        def work():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self.write_log(f"エラー: {e}")
            finally:
                self.uiq.put(done)

        def done():
            self.busy = False
            for b in self.sel_buttons:
                b.state(["!disabled"])
            self.root.configure(cursor="")
            self.write_log("■ 完了\n")
            if refresh_after:
                self.refresh(quiet=True)

        threading.Thread(target=work, daemon=True).start()

    def _report(self, ok: bool, out: str, iid: str | None = None):
        self.write_log(("  ✔ 成功  " if ok else "  ✘ 失敗  ") + ur._short(out))
        if iid:
            uc.wait_settle(2.5)
            self.write_log("  現在の状態: " + ur.describe(uc.current_state(iid)))

    def _check_present(self, d: uc.UsbDevice) -> bool:
        if not d.present:
            messagebox.showinfo(APP, "この機器は現在接続されていません。\n"
                                     "接続し直してから操作するか、「未接続機器の登録を整理」で古い登録を削除できます。")
            return False
        return True

    def act_repair_selected(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        if not d.has_problem and not messagebox.askyesno(
                APP, f"「{d.display_name}」は正常に動作しているようです。\nそれでも修復手順を実行しますか？"):
            return
        steps = ur.plan(d)
        kind = ur.diagnose(d)
        text = "\n".join(f"  {i}. {s[0]}" for i, s in enumerate(steps, 1))
        ans = messagebox.askyesnocancel(
            APP, f"診断: {ur.DIAG_TEXT[kind]}\n\n次の順に試し、直った時点で止めます:\n{text}\n\n"
                 "「はい」= すべて実行\n「いいえ」= ハブ再起動・古い登録の削除をせずに実行")
        if ans is None:
            return
        self._run(f"自動修復: {d.display_name}",
                  lambda: ur.repair_device(d, self.write_log, allow_parent_reset=ans, allow_ghosts=ans))

    def _sel_dev(self):
        try:
            return self._need_sel()
        except Exception:  # noqa: BLE001
            return None

    def act_portmap(self, focus=None):
        w = getattr(self, "_portwin", None)
        if w and w.win.winfo_exists():
            w.win.lift()
            if focus:
                w.focus_device(focus)
            return
        self._portwin = upw.PortWindow(self, focus)

    def act_drivers(self):
        d = self._need_sel()
        if not d:
            return
        udw.DriverWindow(self, d)

    def act_history(self):
        d = self._need_sel()
        if not d:
            return
        ids = [d.instance_id]
        if d.vid == "0000":  # 同じポートの不明デバイスの過去分も
            ids += [x.instance_id for x in self.devices.values() if x.vid == "0000" and x is not d]

        def go():
            ev = udg.device_events(ids)
            self.write_log(f"  記録 {len(ev)} 件（Windows のデバイス構成ログより）")
            for line in udg.summarize(ev):
                self.write_log("  " + line)
            for e in ev[:12]:
                extra = f" 問題={e.problem}" if e.problem else ""
                extra += f" ドライバー={e.driver}" if e.driver else ""
                self.write_log(f"    {e.time}  {e.label}{extra}")
        self._run(f"履歴から診断: {d.display_name}", go, refresh_after=False)

    def act_cycle_port(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        port = ui.port_of(d)
        if not port:
            messagebox.showinfo(APP, "この機器はハブのポートに直接つながっていないため、ポートのリセットはできません。\n"
                                     "（親の USB 機器を選んでください）")
            return
        warn = self._impact_warning(d)
        if warn and not messagebox.askyesno(APP, warn + "\n\nポートをリセットしますか？"):
            return
        self._run(f"ポートをリセット: {d.display_name}",
                  lambda: self._report(*ui.cycle_port(d.parent, port), d.instance_id))

    def act_wu_all(self):
        import usb_drivers as udr
        devs = [d for d in self.devices.values() if d.present]

        def go():
            self.write_log("  Windows Update に問い合わせています…（1〜数分かかります。ダウンロード・インストールはしません）")
            ok, res = udr.wu_search()
            if not ok:
                self.write_log("  ✘ " + str(res))
                return
            hits = 0
            for d in devs:
                ids = udr.device_ids(d.instance_id)
                for u in udr.wu_match(res, ids):
                    hits += 1
                    self.write_log(f"  ⬆ {d.display_name}: {u.get('Title')}（{u.get('Date')}, {u.get('SizeMB')} MB）")
            if hits:
                self.write_log("  → 機器を選んで「🧩 ドライバー管理」→「Windows Update で探す」からインストールできます。")
            else:
                self.write_log("  ✔ 接続中の USB 機器に、Windows Update の新しいドライバーはありません。")
        self._run("USB 機器のドライバー更新を確認", go, refresh_after=False)

    def _power_chain_ids(self, d: uc.UsbDevice) -> list[str]:
        ids = [d.instance_id]
        cur = self.devices.get(d.parent.upper())
        while cur and cur.instance_id.upper().startswith("USB\\") and len(ids) < 8:
            ids.append(cur.instance_id)
            cur = self.devices.get(cur.parent.upper())
        return ids

    def act_power_off(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        ids = self._power_chain_ids(d)
        if not messagebox.askyesno(APP, f"「{d.display_name}」と上流のハブ（計 {len(ids)} 台）について、\n"
                                        "Windows が省電力のために電源を切る機能を無効にします。\n"
                                        "（スリープ復帰後に認識しない・勝手に切断される場合に有効）\n\n"
                                        "設定後、機器を再起動します。実行しますか？"):
            return

        def go():
            self._report(*uc.set_device_power_saving(ids, allow=False))
            self._report(*uc.restart_device(d.instance_id), d.instance_id)
        self._run(f"省電力で切らない: {d.display_name}", go)

    def act_power_on(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        ids = self._power_chain_ids(d)
        if not messagebox.askyesno(APP, f"「{d.display_name}」と上流のハブ（計 {len(ids)} 台）の省電力設定を"
                                        "Windows 既定（電源オフを許可）に戻します。実行しますか？"):
            return
        self._run(f"省電力を元に戻す: {d.display_name}",
                  lambda: self._report(*uc.set_device_power_saving(ids, allow=True)))

    def act_restart(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        warn = self._impact_warning(d)
        if warn and not messagebox.askyesno(APP, warn + "\n\n再起動しますか？"):
            return
        self._run(f"再起動: {d.display_name}", lambda: self._report(*uc.restart_device(d.instance_id), d.instance_id))

    def act_cycle(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        warn = self._impact_warning(d)
        if warn and not messagebox.askyesno(APP, warn + "\n\n無効→有効を実行しますか？"):
            return

        def go():
            if d.problem != 22:
                self.write_log("  無効化しています…")
                self._report(*uc.disable_device(d.instance_id))
                uc.wait_settle(1.5)
            self.write_log("  有効化しています…")
            self._report(*uc.enable_device(d.instance_id), d.instance_id)
        self._run(f"無効→有効: {d.display_name}", go)

    def act_reinstall(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        if not messagebox.askyesno(APP, f"「{d.display_name}」をデバイス一覧から削除し、"
                                        "ハードウェアを再スキャンしてドライバーを読み込み直します。\n"
                                        "（接続されていれば自動で再認識されます）\n\n実行しますか？"):
            return

        def go():
            self._report(*uc.remove_device(d.instance_id))
            uc.wait_settle(1.5)
            self.write_log("  ハードウェアを再スキャンしています…")
            self._report(*uc.rescan(), d.instance_id)
        self._run(f"削除して再検出: {d.display_name}", go)

    def act_parent(self):
        d = self._need_sel()
        if not d or not self._check_present(d) or not self._need_admin():
            return
        p = self.devices.get(d.parent.upper())
        if not p or not p.present:
            messagebox.showinfo(APP, "接続先のハブが見つかりません。")
            return
        n = sum(1 for x in self.devices.values() if x.parent.upper() == p.instance_id.upper() and x.present)
        if not messagebox.askyesno(APP, f"接続先「{p.display_name}」を再起動します。\n"
                                        f"このハブに繋がっている {n} 台の機器が数秒間切断されます。\n"
                                        "（キーボード・マウス・録音中のオーディオ機器などに注意）\n\n実行しますか？"):
            return
        self._run(f"接続先ハブを再起動: {p.display_name}",
                  lambda: self._report(*uc.restart_device(p.instance_id), d.instance_id))

    def act_repair_all(self):
        if not self._need_admin():
            return
        bad = [d for d in self.devices.values() if d.has_problem]
        if not bad:
            if messagebox.askyesno(APP, "現在、問題のある機器は見つかっていません。\n"
                                        "挿しているのに表示されない機器がある場合、ハードウェア再スキャンを実行しますか？"):
                self.act_rescan()
            return
        names = "\n".join(f"・{d.display_name}" for d in bad[:10])
        allow = messagebox.askyesnocancel(
            APP, f"次の {len(bad)} 台を修復します:\n{names}\n\n"
                 "必要に応じて接続先ハブも再起動します（同じハブの機器が一瞬切断されます）。\n"
                 "「はい」= ハブ再起動も許可 / 「いいえ」= ハブ再起動はしない")
        if allow is None:
            return

        def go():
            fixed, total = ur.repair_all(bad, self.write_log, allow_parent_reset=allow)
            self.write_log(f"結果: {total} 台中 {fixed} 台を復旧しました。")
        self._run("問題のある機器をまとめて修復", go)

    def act_rescan(self):
        def go():
            self._report(*uc.rescan())
        self._run("ハードウェア変更のスキャン", go)

    def act_clean(self):
        if not self._need_admin():
            return
        ph = [d for d in self.devices.values() if not d.present]
        if not ph:
            messagebox.showinfo(APP, "未接続機器の登録はありません。")
            return
        d = self.selected()
        if d and not d.present:
            choice = messagebox.askyesnocancel(
                APP, f"選択中の「{d.display_name}」だけ削除しますか？\n\n"
                     f"「はい」= 選択した 1 件のみ / 「いいえ」= 未接続の全 {len(ph)} 件を削除")
            if choice is None:
                return
            targets = [d] if choice else ph
        else:
            if not messagebox.askyesno(
                    APP, f"現在接続されていない USB 機器の登録 {len(ph)} 件を削除します。\n"
                         "古い登録が原因で新しく挿した機器が正しく認識されない場合に有効です。\n"
                         "（削除しても、次に機器を挿したときに自動で登録し直されます）\n\n実行しますか？"):
                return
            targets = ph

        def go():
            n = ur.clean_phantoms(targets, self.write_log)
            self.write_log(f"未接続機器の登録を {n} 件削除しました。")
        self._run("未接続機器の登録を整理", go)

    def act_suspend(self):
        ac, dc = uc.selective_suspend_state()
        st = {1: "有効", 0: "無効", None: "不明"}
        cur_on = ac == 1 or dc == 1
        msg = (f"USB セレクティブサスペンド（使っていない USB 機器の電源を自動で切る省電力機能）\n"
               f"現在: AC 電源時 {st[ac]} / バッテリー時 {st[dc]}\n\n")
        if cur_on:
            msg += ("機器が勝手に切断される・スリープ復帰後に認識しない場合は「無効」にすると改善することがあります。\n\n"
                    "無効にしますか？")
        else:
            msg += "現在は無効になっています。有効（Windows 既定）に戻しますか？"
        if not messagebox.askyesno(APP, msg):
            return
        self._run("USB セレクティブサスペンド設定", lambda: self._report(*uc.set_selective_suspend(not cur_on)))

    def _impact_warning(self, d: uc.UsbDevice) -> str:
        if d.is_controller or d.is_hub:
            n = sum(1 for x in self.devices.values() if x.parent.upper() == d.instance_id.upper() and x.present)
            return f"「{d.display_name}」はハブ/コントローラーです。\n配下の機器（{n} 台以上）が一時的に切断されます。"
        return ""

    def _context(self, e):
        i = self.tree.identify_row(e.y)
        if i:
            self.tree.selection_set(i)
            self.menu.tk_popup(e.x_root, e.y_root)

    def _copy(self, what: str):
        d = self.selected()
        if not d:
            return
        s = d.instance_id if what == "id" else self.detail.get("1.0", "end").strip()
        self.root.clipboard_clear()
        self.root.clipboard_append(s)

    def save_report(self):
        path = filedialog.asksaveasfilename(
            title="レポートを保存", defaultextension=".txt",
            initialfile=f"USB_Report_{dt.datetime.now():%Y%m%d_%H%M}.txt",
            filetypes=[("テキスト", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(build_report(self.devices))
        self.write_log(f"レポートを保存しました: {path}")

    def update_ids(self):
        have = uv.ids_available()
        if not messagebox.askyesno(
                APP, "USB 機器の製品名一覧 (usb.ids, 約 1MB) を linux-usb.org からダウンロードします。\n"
                     "内蔵辞書にない製品名まで表示できるようになります。\n\n"
                     f"保存先: {uv.ids_path()}\n" + ("（現在のファイルを更新します）\n" if have else "") +
                     "\nダウンロードしますか？"):
            return

        def go():
            ok, msg = uv.download_ids()
            self.write_log(("  ✔ " if ok else "  ✘ ") + msg)
        self._run("製品名データの更新", go)

    def relaunch_admin(self):
        if getattr(sys, "frozen", False):
            args = sys.argv[1:]
        else:
            args = [os.path.abspath(__file__), *sys.argv[1:]]
        if uc.relaunch_as_admin(args):
            self.root.destroy()


def build_report(devs: dict[str, uc.UsbDevice]) -> str:
    lines = [f"{APP} レポート  {dt.datetime.now():%Y-%m-%d %H:%M:%S}", "=" * 70]
    bad = [d for d in devs.values() if d.has_problem]
    lines.append(f"問題のある機器: {len(bad)} 台")
    for d in bad:
        lines.append(f"  ⚠ {d.display_name}  — {uc.problem_text(d.problem)[0]}  [{d.instance_id}]")
    lines.append("")
    lines.append("■ 接続中")
    for d in sorted((x for x in devs.values() if x.present), key=lambda x: (not x.is_controller, x.location)):
        lines.append(f"  [{d.state_label}] {d.display_name}")
        lines.append(f"      種類={d.category} ({d.category_detail})  メーカー={d.vendor_name}")
        u = d.usb
        if u:
            ifs = ", ".join(i.label for i in u.unique_ifaces)
            lines.append(f"      規格={u.usb_version} 速度={u.speed_label} 電力={u.max_power_ma}mA 機能=[{ifs}]")
            if u.speed_warning:
                lines.append(f"      ⚠ {u.speed_warning}")
        lines.append(f"      Windowsクラス={d.cls} VID:PID={d.vidpid} 場所={d.location} "
                     f"ドライバー={d.service} {d.driver_version}")
        lines.append(f"      ID={d.instance_id}")
    lines.append("")
    lines.append("■ 未接続（過去に接続）")
    for d in sorted((x for x in devs.values() if not x.present), key=lambda x: x.display_name):
        lines.append(f"  {d.display_name}  [{d.category}]  VID:PID={d.vidpid}  "
                     f"最終接続={fmt_time(d.last_arrival)}  ID={d.instance_id}")
    return "\n".join(lines) + "\n"


def cli(argv: list[str]) -> int:
    devs = load_devices(include_phantom="--all" in argv)
    if "--report" in argv:
        sys.stdout.write(build_report(devs))
        return 0
    for d in sorted(devs.values(), key=lambda x: (not x.is_controller, x.location)):
        if not d.present and "--all" not in argv:
            continue
        mark = "⚠" if d.has_problem else ("○" if not d.present else "✔")
        print(f"{mark} [{d.state_label}] {d.display_name}  <{d.category}: {d.category_detail}>  {d.vidpid}  {d.location}")
        if d.has_problem:
            print(f"     → {uc.problem_text(d.problem)[0]} / {uc.problem_text(d.problem)[1]}")
    return 0


def main():
    if any(a in sys.argv for a in ("--list", "--report")):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        sys.exit(cli(sys.argv[1:]))
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
