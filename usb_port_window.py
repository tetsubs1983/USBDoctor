"""ポート配置図ウィンドウ.

- 自動図: コントローラーごとに端子を並べ、つながっている機器を表示
- 画像: ユーザーが読み込んだマザーボード/背面パネルの画像に、学習した位置で端子を表示
- 端子の特定: 機器を抜き差しすると、どの端子かを検出して選択 → 画像上をクリックして配置
"""
from __future__ import annotations

import os
import queue
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import usb_classify as ucl
import usb_core as uc
import usb_ports as up

APP = "USB Doctor - ポート配置図"

C_OK, C_ERR, C_EMPTY, C_INT = "#2e7d32", "#c62828", "#9e9e9e", "#6d4c41"


class PortWindow:
    def __init__(self, app, focus=None):
        self.app = app
        self.focus = focus
        self.k = app.k
        self.q: queue.Queue = queue.Queue()
        self.board = ("", "")
        self.pmap: up.PortMap | None = None
        self.conns: list[up.Connector] = []
        self.devs: dict[str, uc.UsbDevice] = {}
        self.sel: str | None = None           # 選択中の端子 id
        self.placing = False
        self.identify = False
        self.sig = None
        self.prev_present: set[str] = set()
        self.img_src = None
        self.img_tk = None
        self.img_box = (0, 0, 1, 1)            # 画像の表示位置 (x0, y0, w, h)
        self.flash: str | None = None
        self.scroll_to_sel = False
        self.hover: str | None = None

        self.win = tk.Toplevel(app.root)
        self.win.title("ポート配置図")
        self.win.geometry(f"{int(1360 * self.k)}x{int(860 * self.k)}")
        self.var_view = tk.StringVar(value="auto")
        self.var_empty = tk.BooleanVar(value=True)
        self.var_internal = tk.BooleanVar(value=False)
        self._build()
        self._poll()
        self.status("マザーボード情報を読み込んでいます…")
        threading.Thread(target=self._load_board, daemon=True).start()

    # ------------------------------------------------------------------ UI
    def _build(self):
        top = ttk.Frame(self.win, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        self.lbl_board = ttk.Label(top, text="", font=("Yu Gothic UI", 13, "bold"))
        self.lbl_board.pack(side="left")
        ttk.Button(top, text="メーカーのマニュアルを探す", command=self.act_manual).pack(side="right")
        ttk.Button(top, text="⟳ 更新", command=self.refresh).pack(side="right", padx=4)

        bar = ttk.Frame(self.win, padding=(10, 0, 10, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="表示:").pack(side="left")
        ttk.Radiobutton(bar, text="自動図", value="auto", variable=self.var_view, command=self.draw).pack(side="left")
        self.rb_img = ttk.Radiobutton(bar, text="画像", value="image", variable=self.var_view, command=self.draw)
        self.rb_img.pack(side="left", padx=(4, 12))
        ttk.Checkbutton(bar, text="空いている端子", variable=self.var_empty, command=self.rebuild).pack(side="left")
        ttk.Checkbutton(bar, text="内部接続", variable=self.var_internal, command=self.rebuild).pack(side="left", padx=6)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(bar, text="画像を読み込む…", command=self.act_load_image).pack(side="left", padx=2)
        ttk.Button(bar, text="クリップボードから貼り付け", command=self.act_paste_image).pack(side="left", padx=2)
        ttk.Button(bar, text="画像を外す", command=self.act_clear_image).pack(side="left", padx=2)

        bar2 = ttk.Frame(self.win, padding=(10, 0, 10, 6))
        bar2.pack(fill="x")
        self.btn_ident = ttk.Button(bar2, text="🔍 端子を特定（抜き差しで検出）", command=self.act_identify,
                                    style="Accent.TButton")
        self.btn_ident.pack(side="left", padx=2)
        ttk.Button(bar2, text="📍 選んだ端子を画像に配置", command=self.act_place).pack(side="left", padx=2)
        ttk.Button(bar2, text="配置を消す", command=self.act_unplace).pack(side="left", padx=2)
        ttk.Button(bar2, text="名前を付ける…", command=self.act_label).pack(side="left", padx=2)
        ttk.Button(bar2, text="同じ端子としてまとめる", command=self.act_merge).pack(side="left", padx=2)
        ttk.Button(bar2, text="まとめを解除", command=self.act_split).pack(side="left", padx=2)

        self.lbl_status = tk.Label(self.win, text="", anchor="w", bg="#fff6d6", fg="#5a4500",
                                   font=("Yu Gothic UI", 11, "bold"), padx=10, pady=4)
        self.lbl_status.pack(fill="x", padx=10)

        pw = ttk.PanedWindow(self.win, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        cf = ttk.Frame(pw)
        self.cv = tk.Canvas(cf, bg="#f4f5f7", highlightthickness=0)
        vs = ttk.Scrollbar(cf, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=vs.set)
        self.cv.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Button-1>", self._on_click)
        self.cv.bind("<Motion>", self._on_motion)
        self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 * (e.delta // 120), "units"))
        pw.add(cf, weight=3)

        rf = ttk.Frame(pw)
        cols = ("kind", "dev", "pos")
        self.tree = ttk.Treeview(rf, columns=cols, selectmode="extended", height=14)
        self.tree.heading("#0", text="端子")
        self.tree.heading("kind", text="種類")
        self.tree.heading("dev", text="つながっている機器")
        self.tree.heading("pos", text="配置")
        self.tree.column("#0", width=int(130 * self.k))
        self.tree.column("kind", width=int(150 * self.k))
        self.tree.column("dev", width=int(230 * self.k))
        self.tree.column("pos", width=int(44 * self.k), anchor="center")
        self.tree.tag_configure("err", foreground=C_ERR)
        self.tree.tag_configure("empty", foreground="#888")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.info = tk.Text(rf, height=12, wrap="char", relief="flat", bg="#f7f7f9", font=("Yu Gothic UI", 10),
                            padx=8, pady=6)
        self.info.pack(fill="x", pady=(6, 0))
        self.info.tag_configure("h", font=("Yu Gothic UI", 11, "bold"))
        self.info.tag_configure("k", foreground="#666")
        self.info.tag_configure("err", foreground=C_ERR)
        pw.add(rf, weight=2)

    def status(self, msg: str):
        self.lbl_status.configure(text=msg)

    def _poll(self):
        if not self.win.winfo_exists():
            return
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        if self.identify:
            try:
                s = uc.signature()
                if self.sig is not None and s != self.sig:
                    self.sig = s
                    self.refresh(detect=True)
            except Exception:  # noqa: BLE001
                pass
        self.win.after(400, self._poll)

    # ------------------------------------------------------------------ データ
    def _load_board(self):
        board = up.board_info()
        self.q.put(lambda: self._board_loaded(board))

    def _board_loaded(self, board):
        self.board = board
        name = " ".join(x for x in board if x) or "（マザーボード不明）"
        self.lbl_board.configure(text=f"🖥 {name}")
        self.win.title(f"ポート配置図 — {name}")
        self.pmap = up.PortMap(name)
        self._load_image()
        if self.img_src is not None:
            self.var_view.set("image")
        self.refresh()
        self.status("端子を選ぶと詳細が出ます。「🔍 端子を特定」を押して機器を抜き差しすると、どの端子かを自動で見つけます。")

    def refresh(self, detect: bool = False):
        if not self.pmap:
            return

        def work():
            try:
                devs = self.app_load()
                ports = up.scan_root_ports(devs)
                conns = up.build_connectors(ports, self.pmap)
            except Exception as e:  # noqa: BLE001
                self.q.put(lambda: self.status(f"読み込みエラー: {e}"))
                return
            self.q.put(lambda: self._apply(devs, conns, detect))
        threading.Thread(target=work, daemon=True).start()

    def app_load(self):
        import usb_doctor
        return usb_doctor.load_devices(include_phantom=False)

    def _apply(self, devs, conns, detect):
        if not self.win.winfo_exists():
            return
        present = {k for k, d in devs.items() if k.startswith("USB\\") and "&MI_" not in k and not d.is_hub}
        present_all = {k for k, d in devs.items() if k.startswith("USB\\") and "&MI_" not in k}
        if detect:
            added = present_all - self.prev_present
            removed = self.prev_present - present_all
            self._report_change(devs, conns, added, removed)
        self.prev_present = present_all
        self.devs, self.conns = devs, conns
        if self.focus is not None:
            f, self.focus = self.focus, None
            self.focus_device(f)
            return
        self.rebuild()
        _ = present

    def focus_device(self, dev):
        c = self._conn_of_key(up.root_port_key(self.devs, self.devs.get(dev.instance_id.upper(), dev)))
        if not c:
            self.status(f"「{dev.display_name}」がつながっている端子が見つかりません（未接続、または USB 以外の経路です）。")
            self.rebuild()
            return
        self.sel = c.id
        self.scroll_to_sel = True
        if not c.connectable:
            self.var_internal.set(True)
        self.var_empty.set(True)
        self.rebuild()
        via = "" if dev.instance_id in c.devices else "（ハブ経由）"
        self.status(f"「{dev.display_name}」は 端子 #{c.number}" + (f"「{c.label}」" if c.label else "") +
                    f"（{c.kind}）につながっています{via}")

    def _conn_of_key(self, key: str | None) -> up.Connector | None:
        if not key:
            return None
        for c in self.conns:
            if key in c.keys:
                return c
        return None

    def _report_change(self, devs, conns, added, removed):
        self.conns = conns
        # ハブより末端の機器を優先して報告
        arr = sorted((devs[k] for k in added), key=lambda d: d.is_hub)
        for d in arr:
            c = self._conn_of_key(up.root_port_key(devs, d))
            if not c:
                continue
            self.sel = c.id
            self.scroll_to_sel = True
            self.flash = c.id
            where = f"端子 #{c.number}" + (f"「{c.label}」" if c.label else "") + f"（{c.kind}）"
            via = "" if d.instance_id in c.devices else "（ハブ経由）"
            self.status(f"🔌 「{d.display_name}」は {where} に挿されました{via}")
            self.app.write_log(f"[配置図] {d.display_name} → {where}")
            if self.img_src is not None and c.x is None:
                self.placing = True
                self.status(f"🔌 {where} を検出しました。画像の上で、この端子の位置をクリックしてください。"
                            "（既にある印の上をクリックすると、同じ端子としてまとめます）")
            self.win.after(3000, self._stop_flash)
            return
        if removed:
            self.status(f"⏏ 機器が {len(removed)} 台取り外されました。調べたい端子に機器を挿してください。")

    def _stop_flash(self):
        self.flash = None
        self.draw()

    # ------------------------------------------------------------------ 一覧
    def visible(self) -> list[up.Connector]:
        out = []
        for c in self.conns:
            if not c.connectable and not self.var_internal.get():
                continue
            if not c.devices and not self.var_empty.get():
                continue
            out.append(c)
        return out

    def _state(self, c: up.Connector) -> str:
        if not c.devices:
            return "empty"
        chain = self._chain(c)
        if any(d.has_problem for _, d in chain):
            return "err"
        return "ok"

    def _chain(self, c: up.Connector) -> list[tuple[int, uc.UsbDevice]]:
        out = []
        for iid in c.devices:
            d = self.devs.get(iid.upper())
            if d:
                out.append((0, d))
                out += [(lv + 1, x) for lv, x in up.downstream(self.devs, d.instance_id)]
        return out

    def _main_device(self, c: up.Connector) -> str:
        chain = self._chain(c)
        if not chain:
            return ""
        leaf = [d for _, d in chain if not d.is_hub]
        first = (leaf or [chain[0][1]])[0]
        n = len(leaf)
        name = first.display_name.split("  (")[0]
        return name + (f" ほか {n - 1} 台" if n > 1 else "") + (" (ハブ経由)" if chain[0][1].is_hub and leaf else "")

    def rebuild(self):
        sel_keep = self.sel
        self.tree.delete(*self.tree.get_children())
        groups: dict[str, str] = {}
        for c in self.visible():
            if c.ctrl_id not in groups:
                gid = "ctrl:" + c.ctrl_id
                self.tree.insert("", "end", iid=gid, text=_short_ctrl(c.ctrl_name), open=True)
                groups[c.ctrl_id] = gid
            st = self._state(c)
            name = f"#{c.number}" + (f" {c.label}" if c.label else "")
            self.tree.insert(groups[c.ctrl_id], "end", iid=c.id, text=name,
                             values=(c.kind, self._main_device(c) or "（空き）", "✔" if c.x is not None else ""),
                             tags=(st,))
        if sel_keep and self.tree.exists(sel_keep):
            self.tree.selection_set(sel_keep)
            self.tree.see(sel_keep)
        self.draw()
        self.show_info()

    def _on_tree_select(self, _e=None):
        s = [i for i in self.tree.selection() if not i.startswith("ctrl:")]
        if s:
            if s[0] != self.sel:
                self.scroll_to_sel = True
            self.sel = s[0]
            self.draw()
            self.show_info()

    def selected(self) -> up.Connector | None:
        return next((c for c in self.conns if c.id == self.sel), None)

    def show_info(self):
        t = self.info
        t.configure(state="normal")
        t.delete("1.0", "end")
        c = self.selected()
        if not c:
            t.insert("end", "端子を選ぶと、つながっている機器が表示されます。\n\n", "k")
            t.insert("end", "使い方\n", "h")
            t.insert("end", "1. マザーボードのマニュアルの背面パネル図を画面キャプチャ（Win+Shift+S）して"
                            "「クリップボードから貼り付け」、または写真を「画像を読み込む」。\n"
                            "2. 「🔍 端子を特定」を押し、USB メモリ等を調べたい端子に挿す → 自動で端子を検出。\n"
                            "3. 画像上のその端子の位置をクリック → 記憶されます。\n"
                            "4. 以後は、どの機器がどこに挿さっているかが画像上に表示されます。\n")
            t.configure(state="disabled")
            return
        t.insert("end", f"端子 #{c.number}" + (f"「{c.label}」" if c.label else "") + "\n", "h")
        t.insert("end", f"{c.kind}\n")
        t.insert("end", f"コントローラー: {_short_ctrl(c.ctrl_name)}\n", "k")
        t.insert("end", f"内部の番号: {c.port_text}\n", "k")
        if c.usb3 and not c.usb2:
            t.insert("end", "※ USB 2.0 側の番号は、USB 2.0 の機器をこの端子に挿すと自動で結び付きます。\n", "k")
        chain = self._chain(c)
        if not chain:
            t.insert("end", "\n何もつながっていません。\n", "k")
        else:
            t.insert("end", "\nつながっている機器\n", "h")
            for lv, d in chain:
                cat = ucl.ICONS.get(d.category, "●")
                line = "   " * lv + f"{cat} {d.display_name}  [{d.category}]"
                if d.usb and d.usb.speed_short:
                    line += f"  {d.usb.speed_short}"
                t.insert("end", line + "\n", "err" if d.has_problem else "")
        t.configure(state="disabled")

    # ------------------------------------------------------------------ 描画
    def draw(self):
        if not self.win.winfo_exists():
            return
        self.cv.delete("all")
        if self.var_view.get() == "image" and self.img_src is not None:
            self._draw_image()
        else:
            self._draw_auto()

    def _color(self, c: up.Connector) -> str:
        st = self._state(c)
        if st == "err":
            return C_ERR
        if st == "ok":
            return C_OK
        return C_INT if not c.connectable else C_EMPTY

    def _draw_auto(self):
        cv = self.cv
        W = max(cv.winfo_width(), 400)
        k = self.k
        tw, th, gap = int(250 * k), int(118 * k), int(10 * k)
        sel_y = None
        cols = max(1, (W - gap) // (tw + gap))
        y = gap
        by_ctrl: dict[str, list[up.Connector]] = {}
        for c in self.visible():
            by_ctrl.setdefault(c.ctrl_id, []).append(c)
        for cid, cs in by_ctrl.items():
            cv.create_text(gap, y, anchor="nw", text="🖥 " + _short_ctrl(cs[0].ctrl_name) + f"   （端子 {len(cs)} 個）",
                           font=("Yu Gothic UI", 11, "bold"), fill="#333")
            y += int(28 * k)
            for i, c in enumerate(cs):
                x0 = gap + (i % cols) * (tw + gap)
                y0 = y + (i // cols) * (th + gap)
                self._tile(c, x0, y0, tw, th)
                if c.id == self.sel:
                    sel_y = y0
            y += ((len(cs) - 1) // cols + 1) * (th + gap) + int(8 * k)
        if not by_ctrl:
            cv.create_text(20, 20, anchor="nw", text="表示する端子がありません", fill="#666")
        cv.configure(scrollregion=(0, 0, W, y + 20))
        if self.scroll_to_sel and sel_y is not None:
            self.scroll_to_sel = False
            total = y + 20
            view = max(cv.winfo_height(), 1)
            if total > view:
                cv.yview_moveto(max(0.0, (sel_y - view / 3) / total))

    def _tile(self, c: up.Connector, x0, y0, w, h):
        cv, k = self.cv, self.k
        col = self._color(c)
        sel = c.id == self.sel
        flash = c.id == self.flash
        tag = f"c:{c.id}"
        cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill="#fffbe6" if flash else ("#e8f0fe" if sel else "white"),
                            outline="#1a73e8" if sel else "#d0d4da", width=3 if sel else 1, tags=tag)
        # 端子の形
        sx, sy = x0 + int(12 * k), y0 + int(14 * k)
        if c.type_c:
            sw, sh = int(40 * k), int(16 * k)
            cv.create_rectangle(sx, sy, sx + sw, sy + sh, fill=col, outline="", tags=tag)
            cv.create_oval(sx - sh // 2, sy, sx + sh // 2, sy + sh, fill=col, outline="", tags=tag)
            cv.create_oval(sx + sw - sh // 2, sy, sx + sw + sh // 2, sy + sh, fill=col, outline="", tags=tag)
            cv.create_rectangle(sx + 4, sy + sh // 2 - 2, sx + sw - 4, sy + sh // 2 + 2, fill="white", outline="",
                                tags=tag)
        else:
            sw, sh = int(46 * k), int(20 * k)
            cv.create_rectangle(sx, sy, sx + sw, sy + sh, fill=col, outline="", tags=tag)
            inner = "#1565c0" if c.usb3 else "white"
            cv.create_rectangle(sx + 5, sy + 4, sx + sw - 5, sy + sh // 2, fill=inner, outline="", tags=tag)
        cv.create_text(sx + int(60 * k), y0 + int(10 * k), anchor="nw", text=f"#{c.number}",
                       font=("Yu Gothic UI", 13, "bold"), fill="#222", tags=tag)
        cv.create_text(sx + int(100 * k), y0 + int(13 * k), anchor="nw", text=c.kind,
                       font=("Yu Gothic UI", 9), fill="#555", tags=tag, width=w - int(115 * k))
        if c.label:
            cv.create_text(x0 + int(12 * k), y0 + int(42 * k), anchor="nw", text=c.label,
                           font=("Yu Gothic UI", 9, "bold"), fill="#1a4f8b", tags=tag, width=w - 20)
        dev = self._main_device(c) or "（空き）"
        cv.create_text(x0 + int(12 * k), y0 + int(62 * k), anchor="nw", text=dev,
                       font=("Yu Gothic UI", 10, "bold" if c.devices else "normal"),
                       fill=C_ERR if self._state(c) == "err" else ("#222" if c.devices else "#999"),
                       tags=tag, width=w - 20)
        if c.x is not None:
            cv.create_text(x0 + w - 8, y0 + h - 6, anchor="se", text="📍", tags=tag)

    def _draw_image(self):
        from PIL import Image, ImageTk
        cv = self.cv
        W, H = max(cv.winfo_width(), 200), max(cv.winfo_height(), 200)
        iw, ih = self.img_src.size
        s = min(W / iw, H / ih)
        w, h = max(1, int(iw * s)), max(1, int(ih * s))
        x0, y0 = (W - w) // 2, (H - h) // 2
        self.img_box = (x0, y0, w, h)
        if getattr(self, "_img_key", None) != (id(self.img_src), w, h):
            self.img_tk = ImageTk.PhotoImage(self.img_src.resize((w, h), Image.LANCZOS))
            self._img_key = (id(self.img_src), w, h)
        cv.create_image(x0, y0, anchor="nw", image=self.img_tk)
        cv.configure(scrollregion=(0, 0, W, H))
        r = int(13 * self.k)
        placed = 0
        for c in self.conns:
            if c.x is None:
                continue
            placed += 1
            px, py = x0 + c.x * w, y0 + c.y * h
            col = self._color(c)
            tag = f"c:{c.id}"
            if c.id == self.sel or c.id == self.flash:
                cv.create_oval(px - r - 7, py - r - 7, px + r + 7, py + r + 7, outline="#ffeb3b", width=4, tags=tag)
            cv.create_oval(px - r, py - r, px + r, py + r, fill=col, outline="white", width=2, tags=tag)
            cv.create_text(px, py, text=str(c.number), fill="white", font=("Yu Gothic UI", 9, "bold"), tags=tag)
            if c.id in (self.sel, self.flash, self.hover):
                self._marker_label(c, px, py, r, col)
        cv.tag_raise("label")
        if self.placing:
            cv.create_text(W // 2, 14, text="📍 画像の上で端子の位置をクリック（Esc で中止）",
                           font=("Yu Gothic UI", 11, "bold"), fill="#b00020")
        elif placed == 0:
            cv.create_text(W // 2, 14, text="まだ端子が配置されていません。「🔍 端子を特定」で機器を抜き差しして配置してください。",
                           font=("Yu Gothic UI", 10, "bold"), fill="#b00020")

    def _marker_label(self, c: up.Connector, px, py, r, col):
        cv = self.cv
        text = f"#{c.number}" + (f" {c.label}" if c.label else "") + f"  {c.kind}\n" + (self._main_device(c) or "（空き）")
        W = cv.winfo_width()
        anchor, tx = ("w", px + r + 8) if px < W * 0.6 else ("e", px - r - 8)
        tid = cv.create_text(tx, py, anchor=anchor, text=text, font=("Yu Gothic UI", 10, "bold"), fill="#111",
                             tags="label")
        bb = cv.bbox(tid)
        rid = cv.create_rectangle(bb[0] - 6, bb[1] - 3, bb[2] + 6, bb[3] + 3, fill="white", outline=col, width=2,
                                  tags="label")
        cv.tag_lower(rid, tid)

    def _on_motion(self, e):
        if self.var_view.get() != "image" or self.img_src is None:
            return
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        hit = None
        for it in self.cv.find_overlapping(x - 1, y - 1, x + 1, y + 1):
            for tg in self.cv.gettags(it):
                if tg.startswith("c:"):
                    hit = tg[2:]
        if hit != self.hover:
            self.hover = hit
            self.cv.configure(cursor="hand2" if hit else ("crosshair" if self.placing else ""))
            self.draw()

    def _on_click(self, e):
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        if self.placing and self.var_view.get() == "image" and self.img_src is not None:
            self._place_at(x, y)
            return
        items = self.cv.find_overlapping(x - 2, y - 2, x + 2, y + 2)
        for it in reversed(items):
            for tg in self.cv.gettags(it):
                if tg.startswith("c:"):
                    self.sel = tg[2:]
                    if self.tree.exists(self.sel):
                        self.tree.selection_set(self.sel)
                        self.tree.see(self.sel)
                    self.draw()
                    self.show_info()
                    return

    def _place_at(self, x, y):
        c = self.selected()
        if not c:
            self.placing = False
            return
        x0, y0, w, h = self.img_box
        rx, ry = (x - x0) / w, (y - y0) / h
        if not (0 <= rx <= 1 and 0 <= ry <= 1):
            return
        # 既存の印の近くなら「同じ端子」としてまとめる
        r = 18 * self.k
        for o in self.conns:
            if o.id != c.id and o.x is not None and abs(x0 + o.x * w - x) < r and abs(y0 + o.y * h - y) < r:
                if messagebox.askyesno(APP, f"端子 #{o.number}（{o.kind}）の印の上です。\n"
                                            f"端子 #{c.number} と同じ物理端子（USB2 側と USB3 側など）としてまとめますか？",
                                       parent=self.win):
                    self.pmap.link(o.keys + c.keys)
                    self.pmap.save()
                    self.placing = False
                    self.sel = None
                    self.status(f"端子 #{o.number} と #{c.number} を同じ端子としてまとめました。")
                    self.refresh()
                    return
        self.pmap.set_pos(c.keys, rx, ry)
        self.pmap.save()
        c.x, c.y = rx, ry
        self.placing = False
        self.status(f"📍 端子 #{c.number} の位置を記憶しました。" +
                    ("続けて別の端子に機器を挿してください。" if self.identify else ""))
        self.rebuild()

    # ------------------------------------------------------------------ 画像
    def _load_image(self):
        self.img_src = None
        if self.pmap and self.pmap.image and os.path.exists(self.pmap.image):
            try:
                from PIL import Image
                self.img_src = Image.open(self.pmap.image).convert("RGB")
            except Exception:  # noqa: BLE001
                self.img_src = None

    def _store_image(self, img):
        dest = os.path.join(up.map_dir(), up._safe(self.pmap.board) + "_image.png")
        img.convert("RGB").save(dest)
        self.pmap.image = dest
        self.pmap.save()
        self._load_image()
        self.var_view.set("image")
        self.draw()
        self.status("画像を設定しました。「🔍 端子を特定」で機器を抜き差しし、画像上の位置をクリックしていってください。")

    def act_load_image(self):
        if not self.pmap:
            return
        path = filedialog.askopenfilename(parent=self.win, title="マザーボード / 背面パネルの画像を選択",
                                          filetypes=[("画像", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("すべて", "*.*")])
        if not path:
            return
        try:
            from PIL import Image
            self._store_image(Image.open(path))
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, f"画像を開けませんでした: {e}", parent=self.win)

    def act_paste_image(self):
        if not self.pmap:
            return
        try:
            from PIL import Image, ImageGrab
            img = ImageGrab.grabclipboard()
            if isinstance(img, list) and img:
                img = Image.open(img[0])
        except Exception as e:  # noqa: BLE001
            img = None
            err = str(e)
        else:
            err = ""
        if img is None or not hasattr(img, "size"):
            messagebox.showinfo(APP, "クリップボードに画像がありません。\n"
                                     "マニュアルの背面パネル図を Win+Shift+S で切り取ってから押してください。" +
                                (f"\n({err})" if err else ""), parent=self.win)
            return
        self._store_image(img)

    def act_clear_image(self):
        if not self.pmap or not self.pmap.image:
            return
        if not messagebox.askyesno(APP, "画像を外します（端子の位置の記憶は残ります）。よろしいですか？", parent=self.win):
            return
        self.pmap.image = ""
        self.pmap.save()
        self.img_src = None
        self.var_view.set("auto")
        self.draw()

    # ------------------------------------------------------------------ 操作
    def act_identify(self):
        self.identify = not self.identify
        if self.identify:
            self.btn_ident.configure(text="■ 特定を終了")
            self.sig = uc.signature()
            self.status("🔍 調べたい端子に USB 機器（USB メモリなど）を挿してください。抜いて挿し直しても検出できます。")
        else:
            self.btn_ident.configure(text="🔍 端子を特定（抜き差しで検出）")
            self.placing = False
            self.status("特定モードを終了しました。")
            self.draw()

    def act_place(self):
        c = self.selected()
        if not c:
            messagebox.showinfo(APP, "右の一覧から端子を選んでください。", parent=self.win)
            return
        if self.img_src is None:
            messagebox.showinfo(APP, "先に「画像を読み込む」か「クリップボードから貼り付け」で画像を設定してください。",
                                parent=self.win)
            return
        self.var_view.set("image")
        self.placing = True
        self.win.bind("<Escape>", lambda e: self._cancel_place())
        self.draw()
        self.status(f"📍 画像の上で 端子 #{c.number} の位置をクリックしてください（Esc で中止）")

    def _cancel_place(self):
        self.placing = False
        self.draw()
        self.status("配置を中止しました。")

    def act_unplace(self):
        c = self.selected()
        if not c or c.x is None:
            return
        self.pmap.set_pos(c.keys, None, None)
        self.pmap.save()
        self.refresh()

    def act_label(self):
        c = self.selected()
        if not c:
            messagebox.showinfo(APP, "右の一覧から端子を選んでください。", parent=self.win)
            return
        s = simpledialog.askstring(APP, f"端子 #{c.number} の名前（例: 背面 上段 左 / 前面 右 / 背面 Type-C 40Gbps）",
                                   initialvalue=c.label, parent=self.win)
        if s is None:
            return
        self.pmap.set_label(c.keys, s.strip())
        self.pmap.save()
        self.refresh()

    def act_merge(self):
        ids = [i for i in self.tree.selection() if not i.startswith("ctrl:")]
        cs = [c for c in self.conns if c.id in ids]
        if len(cs) < 2:
            messagebox.showinfo(APP, "Ctrl キーを押しながら、まとめたい端子を 2 つ以上選んでください。\n"
                                     "（例: 同じ穴の USB 2.0 側と USB 3.0 側）", parent=self.win)
            return
        keys = [k for c in cs for k in c.keys]
        self.pmap.link(keys)
        self.pmap.save()
        self.sel = None
        self.refresh()

    def act_split(self):
        c = self.selected()
        if not c or len(c.ports) < 2:
            return
        if not messagebox.askyesno(APP, f"端子 #{c.number} のまとめ（{c.port_text}）を解除しますか？", parent=self.win):
            return
        self.pmap.unlink(c.keys)
        self.pmap.save()
        self.refresh()

    def act_manual(self):
        maker, model = self.board
        if not model:
            return
        os.startfile(up.manual_search_url(maker, model))


def _short_ctrl(name: str) -> str:
    n = name.replace(" (Microsoft)", "").replace("eXtensible Host Controller", "xHCI")
    return n.split("  [")[0]
