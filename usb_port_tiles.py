"""メイン画面の「ポート図」表示.

PC 本体の USB 端子ごとにタイルを並べ、タイルの中にその端子の先にある機器（ハブ経由も含む）を
すべて描く。タイルを選ぶと右の詳細欄に各機器の状態をまとめて表示し、機器名を選ぶとその機器の
詳細と修復ボタンが使える。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import usb_classify as ucl
import usb_core as uc
import usb_ports as up

C_OK, C_ERR, C_EMPTY, C_INT, C_WARN = "#2e7d32", "#c62828", "#9e9e9e", "#6d4c41", "#e09100"
C_USB3 = "#1565c0"
FONT = "Yu Gothic UI"


class PortTileView:
    def __init__(self, parent, app):
        self.app = app
        self.k = app.k
        self.frame = ttk.Frame(parent)
        self.q: queue.Queue = queue.Queue()
        self.board_name = ""
        self.conns: list[up.Connector] = []
        self.sel_conn: str | None = None      # 選択中の端子 id
        self.sel_dev: str | None = None       # 選択中の機器 (instance id, 大文字)
        self.hover: str | None = None
        self.busy = False
        self.pending = False
        self.scroll_to_sel = False
        self.pending_focus = None   # 読み込み後に選ぶ機器 (起動時の問題機器など)
        self.var_empty = tk.BooleanVar(value=False)
        self.var_internal = tk.BooleanVar(value=False)
        self.f_name = tkfont.Font(family=FONT, size=10, weight="bold")
        self.f_body = tkfont.Font(family=FONT, size=10)
        self.f_sub = tkfont.Font(family=FONT, size=9)
        self.f_num = tkfont.Font(family=FONT, size=14, weight="bold")
        self._build()
        self._poll()
        threading.Thread(target=self._load_board, daemon=True).start()

    # ------------------------------------------------------------------ UI
    def _build(self):
        bar = ttk.Frame(self.frame)
        bar.pack(fill="x", pady=(0, 4))
        self.lbl_board = ttk.Label(bar, text="🖥 マザーボード情報を読み込み中…", font=(FONT, 10, "bold"))
        self.lbl_board.pack(side="left")
        ttk.Checkbutton(bar, text="空いている端子", variable=self.var_empty, command=self.draw).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(bar, text="内部接続", variable=self.var_internal, command=self.draw).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="🗺 画像で配置・名前付け…", command=self._open_map).pack(side="right")
        leg = tk.Canvas(bar, height=int(18 * self.k), width=int(250 * self.k), highlightthickness=0,
                        bg="SystemButtonFace")
        leg.pack(side="right", padx=8)
        self._legend(leg)

        body = ttk.Frame(self.frame)
        body.pack(fill="both", expand=True)
        self.cv = tk.Canvas(body, bg="#f4f5f7", highlightthickness=0)
        vs = ttk.Scrollbar(body, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=vs.set)
        self.cv.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Button-1>", self._on_click)
        self.cv.bind("<Button-3>", self._on_right)
        self.cv.bind("<Motion>", self._on_motion)
        self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 * (e.delta // 120), "units"))

    def _legend(self, cv):
        k = self.k
        x = 2
        for col, text in ((C_OK, "使用中"), (C_ERR, "問題あり"), (C_EMPTY, "空き")):
            cv.create_rectangle(x, 4 * k, x + 12 * k, 14 * k, fill=col, outline="")
            cv.create_text(x + 16 * k, 9 * k, anchor="w", text=text, font=(FONT, 9), fill="#444")
            x += 72 * k

    def _poll(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.frame.after(120, self._poll)

    def _open_map(self):
        d = self.app.devices.get(self.sel_dev) if self.sel_dev else None
        self.app.act_portmap(d)

    # ------------------------------------------------------------------ データ
    def _load_board(self):
        maker, model = up.board_info()
        name = " ".join(x for x in (maker, model) if x) or "（マザーボード不明）"
        self.q.put(lambda: self._board_loaded(name))

    def _board_loaded(self, name: str):
        self.board_name = name
        self.lbl_board.configure(text=f"🖥 {name}")
        self.update(self.app.devices)

    def update(self, devs: dict[str, uc.UsbDevice]):
        """機器一覧が更新されたら呼ぶ (表示中のときだけ走査する)."""
        if not self.board_name or not devs:
            return
        if self.busy:
            self.pending = True
            return
        self.busy = True

        def work():
            try:
                ports = up.scan_root_ports(devs)
                conns = up.build_connectors(ports, up.PortMap(self.board_name))
            except Exception as e:  # noqa: BLE001
                self.q.put(lambda: self.app.write_log(f"ポート図の取得エラー: {e}"))
                conns = None
            self.q.put(lambda: self._applied(conns))
        threading.Thread(target=work, daemon=True).start()

    def _applied(self, conns):
        self.busy = False
        if conns is not None:
            self.conns = conns
            if self.sel_conn and not any(c.id == self.sel_conn for c in conns):
                self.sel_conn = None
            if self.sel_dev and self.sel_dev not in self.app.devices:
                self.sel_dev = None
            if self.pending_focus is not None and conns:
                d, self.pending_focus = self.pending_focus, None
                self.focus_device(d)
            self.draw()
            if self.app.var_view.get() == "port":
                self.app.show_detail()
        if self.pending:
            self.pending = False
            self.update(self.app.devices)

    # ------------------------------------------------------------------ 補助
    def chain(self, c: up.Connector) -> list[tuple[int, uc.UsbDevice]]:
        devs = self.app.devices
        out = []
        for iid in c.devices:
            d = devs.get(iid.upper())
            if d:
                out.append((0, d))
                out += [(lv + 1, x) for lv, x in up.downstream(devs, d.instance_id)]
        return out

    def state(self, c: up.Connector) -> str:
        ch = self.chain(c)
        if not ch:
            return "empty"
        if any(d.has_problem for _, d in ch):
            return "err"
        if any(self.app._warnings(d) for _, d in ch if not d.has_problem):
            return "warn"
        return "ok"

    def color(self, c: up.Connector) -> str:
        st = self.state(c)
        if st == "err":
            return C_ERR
        if st in ("ok", "warn"):
            return C_OK
        return C_INT if not c.connectable else C_EMPTY

    def selected_conn(self) -> up.Connector | None:
        return next((c for c in self.conns if c.id == self.sel_conn), None)

    def visible(self) -> list[up.Connector]:
        q = self.app.var_search.get().strip().lower()
        only_bad = self.app.var_problem.get()
        cat = self.app.var_cat.get()
        out = []
        for c in self.conns:
            ch = self.chain(c)
            if not c.connectable and not self.var_internal.get() and not (ch and self.sel_conn == c.id):
                continue
            if not ch and not self.var_empty.get():
                continue
            if only_bad and not any(d.has_problem for _, d in ch):
                continue
            if cat and cat != "すべて" and not any(d.category == cat for _, d in ch):
                continue
            if q and not any(q in (d.display_name + " " + d.category + " " + d.vendor_name).lower()
                             for _, d in ch) and q not in f"#{c.number}" and q not in c.label.lower():
                continue
            out.append(c)
        return out

    def conn_of_device(self, d: uc.UsbDevice) -> up.Connector | None:
        key = up.root_port_key(self.app.devices, d)
        if not key:
            return None
        return next((c for c in self.conns if key in c.keys), None)

    def _fit(self, text: str, font: tkfont.Font, width: float) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    # ------------------------------------------------------------------ 描画
    def _tile_height(self, c: up.Connector) -> int:
        k = self.k
        h = 52
        ch = self.chain(c)
        if not ch:
            h += 26
        for _, d in ch:
            h += 24 if d.is_hub else 40
        return int((h + 8) * k)

    def draw(self):
        cv = self.cv
        if not cv.winfo_exists():
            return
        top = cv.yview()[0]
        cv.delete("all")
        k = self.k
        W = max(cv.winfo_width(), 400)
        gap = int(10 * k)
        tw = int(300 * k)
        cols = max(1, (W - gap) // (tw + gap))
        tw = (W - gap) // cols - gap
        y = gap
        sel_y = None
        groups: dict[str, list[up.Connector]] = {}
        for c in self.visible():
            groups.setdefault(c.ctrl_id, []).append(c)
        if not self.conns:
            cv.create_text(20, 20, anchor="nw", text="端子の情報を読み込んでいます…", fill="#666", font=(FONT, 11))
        elif not groups:
            cv.create_text(20, 20, anchor="nw", text="条件に合う端子がありません（上のチェックや検索・種類を確認してください）",
                           fill="#666", font=(FONT, 11))
        for cid, cs in groups.items():
            n_dev = sum(1 for c in cs for _, d in self.chain(c) if not d.is_hub)
            cv.create_text(gap, y, anchor="nw", font=(FONT, 11, "bold"), fill="#333",
                           text=f"🖥 {_short_ctrl(cs[0].ctrl_name)}   （端子 {len(cs)} 個・機器 {n_dev} 台）")
            y += int(28 * k)
            colh = [y] * cols          # 短い列から順に詰める (隙間を作らない)
            for c in cs:
                i = colh.index(min(colh))
                th = self._tile_height(c)
                self._tile(c, gap + i * (tw + gap), colh[i], tw, th)
                if c.id == self.sel_conn:
                    sel_y = colh[i]
                colh[i] += th + gap
            y = max(colh)
            y += int(6 * k)
        total = y + 20
        cv.configure(scrollregion=(0, 0, W, total))
        if self.scroll_to_sel and sel_y is not None:
            self.scroll_to_sel = False
            view = max(cv.winfo_height(), 1)
            cv.yview_moveto(max(0.0, (sel_y - view / 4) / total) if total > view else 0)
        else:
            cv.yview_moveto(top)

    def _shape(self, c: up.Connector, sx, sy, col, tag):
        cv, k = self.cv, self.k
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
            cv.create_rectangle(sx + 5, sy + 4, sx + sw - 5, sy + sh // 2, fill=C_USB3 if c.usb3 else "white",
                                outline="", tags=tag)

    def _tile(self, c: up.Connector, x0, y0, w, h):
        cv, k = self.cv, self.k
        tag = f"t:{c.id}"
        sel = c.id == self.sel_conn
        st = self.state(c)
        col = self.color(c)
        border = "#1a73e8" if sel else ("#e8a0a0" if st == "err" else "#d0d4da")
        cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill="#eef4ff" if sel else "white", outline=border,
                            width=3 if sel else (2 if st == "err" else 1), tags=tag)
        # 見出し: コネクタ形状 + 番号 + 種類
        sx, sy = x0 + int(14 * k), y0 + int(12 * k)
        self._shape(c, sx, sy, col, tag)
        cv.create_text(x0 + int(70 * k), y0 + int(8 * k), anchor="nw", text=f"#{c.number}", font=self.f_num,
                       fill="#222", tags=tag)
        kind = c.kind.replace(" (2.0 側未確認)", "")
        sub = c.label or ""
        cv.create_text(x0 + int(112 * k), y0 + int(9 * k), anchor="nw", tags=tag, fill="#555", font=self.f_sub,
                       text=self._fit(kind, self.f_sub, w - 122 * k))
        if sub:
            cv.create_text(x0 + int(112 * k), y0 + int(25 * k), anchor="nw", tags=tag, fill="#1a4f8b",
                           font=(FONT, 9, "bold"), text=self._fit(sub, self.f_sub, w - 122 * k))
        if c.x is not None:
            cv.create_text(x0 + w - 6, y0 + 6, anchor="ne", text="📍", tags=tag)
        cv.create_line(x0 + 8, y0 + int(46 * k), x0 + w - 8, y0 + int(46 * k), fill="#e3e6ea", tags=tag)

        y = y0 + int(52 * k)
        ch = self.chain(c)
        if not ch:
            cv.create_text(x0 + int(14 * k), y + int(4 * k), anchor="nw", text="（空き）", fill="#999",
                           font=self.f_body, tags=tag)
            return
        for lv, d in ch:
            self._dev_line(d, lv, x0, y, w)
            y += int((24 if d.is_hub else 40) * k)

    def _dev_line(self, d: uc.UsbDevice, lv: int, x0, y, w):
        cv, k = self.cv, self.k
        key = d.instance_id.upper()
        tag = f"d:{key}"
        lh = int((24 if d.is_hub else 40) * k) - 2
        sel = key == self.sel_dev
        hov = key == self.hover
        if sel or hov:
            cv.create_rectangle(x0 + 4, y - 2, x0 + w - 4, y + lh, fill="#d6e4ff" if sel else "#f1f4f9",
                                outline="#1a73e8" if sel else "", tags=tag)
        else:
            cv.create_rectangle(x0 + 4, y - 2, x0 + w - 4, y + lh, fill="", outline="", tags=tag)
        ix = x0 + int((12 + lv * 16) * k)
        if lv:
            cv.create_text(ix - int(13 * k), y + int(1 * k), anchor="nw", text="└", fill="#aaa", font=self.f_body,
                           tags=tag)
        warns = [] if d.has_problem else self.app._warnings(d)
        dot = C_ERR if d.has_problem else (C_WARN if warns else C_OK)
        r = int(4 * k)
        cy = y + int(10 * k)
        cv.create_oval(ix, cy - r, ix + 2 * r, cy + r, fill=dot, outline="", tags=tag)
        icon = ucl.ICONS.get(d.category, "●")
        tx = ix + int(14 * k)
        avail = x0 + w - tx - int(12 * k)
        if d.is_hub:
            ports = d.hub_ports or (d.usb.hub_ports if d.usb else 0)
            text = f"{icon} ハブ" + (f"（{ports} ポート）" if ports else "")
            if d.usb and d.usb.speed_short:
                text += f"  {d.usb.speed_short}"
            cv.create_text(tx, y, anchor="nw", text=self._fit(text, self.f_body, avail), font=self.f_body,
                           fill="#555", tags=tag)
            return
        name = d.display_name.split("  (")[0].split("  [")[0]
        cv.create_text(tx, y, anchor="nw", text=self._fit(f"{icon} {name}", self.f_name, avail), font=self.f_name,
                       fill=C_ERR if d.has_problem else "#111", tags=tag)
        if d.has_problem:
            sub = uc.problem_text(d.problem)[0]
        else:
            parts = [d.category_detail or d.category]
            if d.usb and d.usb.speed_short:
                parts.append(d.usb.speed_short)
            if d.usb and d.usb.max_power_ma:
                parts.append(f"{d.usb.max_power_ma}mA")
            if warns:
                parts.append("⚠ " + warns[0].split("。")[0])
            sub = " · ".join(p for p in parts if p)
        cv.create_text(tx + int(18 * k), y + int(19 * k), anchor="nw", text=self._fit(sub, self.f_sub, avail - 18 * k),
                       font=self.f_sub, fill=C_ERR if d.has_problem else ("#a15c00" if warns else "#666"), tags=tag)

    # ------------------------------------------------------------------ 操作
    def _hit(self, e):
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        dev = conn = None
        for it in self.cv.find_overlapping(x - 1, y - 1, x + 1, y + 1):
            for tg in self.cv.gettags(it):
                if tg.startswith("d:"):
                    dev = tg[2:]
                elif tg.startswith("t:"):
                    conn = tg[2:]
        if dev and not conn:
            d = self.app.devices.get(dev)
            c = self.conn_of_device(d) if d else None
            conn = c.id if c else None
        return conn, dev

    def _on_click(self, e):
        conn, dev = self._hit(e)
        if not conn:
            return
        self.sel_conn = conn
        self.sel_dev = dev
        self.draw()
        self.app.show_detail()

    def _on_right(self, e):
        conn, dev = self._hit(e)
        if not dev:
            return
        self.sel_conn, self.sel_dev = conn, dev
        self.draw()
        self.app.show_detail()
        self.app.menu.tk_popup(e.x_root, e.y_root)

    def _on_motion(self, e):
        _, dev = self._hit(e)
        if dev != self.hover:
            self.hover = dev
            self.cv.configure(cursor="hand2" if dev else "")
            self.draw()

    def focus_device(self, d: uc.UsbDevice | None):
        """一覧で選んでいた機器をポート図でも選んだ状態にする."""
        if not d:
            return
        c = self.conn_of_device(d)
        if c:
            self.sel_conn = c.id
            self.sel_dev = d.instance_id.upper() if d.instance_id.upper().startswith("USB\\") else None
            if not c.connectable:
                self.var_internal.set(True)
            self.scroll_to_sel = True
            self.draw()

    # ------------------------------------------------------------------ 詳細欄
    def render_detail(self, t: tk.Text):
        """端子を選んだときの詳細欄 (その端子の先にある全機器の状態)."""
        c = self.selected_conn()
        if not c:
            t.insert("end", "端子のタイルを選ぶと、その先につながっている機器の状態がここに表示されます。\n\n", "k")
            t.insert("end", "見方\n", "h")
            t.insert("end", "・タイル左上の形がコネクタの形です（長方形=Type-A、楕円=Type-C、青い舌=USB 3.x）。\n"
                            "・色: 緑=使用中、赤=問題のある機器がある、灰=空き。\n"
                            "・タイルの中の機器名をクリックすると、その機器の詳細が表示され、下の修復ボタンが使えます。\n"
                            "・端子の名前（背面 上段 など）や画像上の位置は「🗺 画像で配置・名前付け」で登録できます。\n")
            return
        ch = self.chain(c)
        t.insert("end", f"端子 #{c.number}" + (f"「{c.label}」" if c.label else "") + "\n", "h")
        t.insert("end", f"{c.kind}\n", "cat")
        bad = [d for _, d in ch if d.has_problem]
        leaf = [d for _, d in ch if not d.is_hub]
        hubs = [d for _, d in ch if d.is_hub]
        if not ch:
            t.insert("end", "● 何もつながっていません\n", "k")
        elif bad:
            t.insert("end", f"● {len(bad)} 台に問題があります（接続 {len(leaf)} 台" +
                     (f"・ハブ {len(hubs)} 個" if hubs else "") + "）\n", "bad")
        else:
            t.insert("end", f"● 接続 {len(leaf)} 台" + (f"・ハブ {len(hubs)} 個" if hubs else "") + "、すべて正常\n",
                     "good")
        t.insert("end", f"コントローラー: {_short_ctrl(c.ctrl_name)}\n内部の番号: {c.port_text}\n", "k")
        total_ma = sum(d.usb.max_power_ma for _, d in ch if d.usb and d.usb.max_power_ma and not d.is_hub)
        if total_ma:
            lim = 900 if c.usb3 else 500
            t.insert("end", f"機器の要求電力の合計: {total_ma} mA", "k")
            if hubs and all(h.hub_bus_powered is False or (h.usb and h.usb.hub_bus_powered is False) for h in hubs):
                t.insert("end", "（セルフパワーのハブ経由）\n", "k")
            elif total_ma > lim:
                t.insert("end", f"\n⚠ 端子 1 つの目安（{lim} mA）を超えています。電源付きハブの利用を検討してください。\n",
                         "warn")
            else:
                t.insert("end", "\n", "k")

        for lv, d in ch:
            icon = ucl.ICONS.get(d.category, "●")
            pre = "    " * lv + ("└ " if lv else "")
            t.insert("end", f"{pre}{icon} {d.display_name}\n", "sec")
            ind = "    " * lv + "   "
            rows: list[tuple[str, str, str]] = []
            if d.has_problem:
                title, hint = uc.problem_text(d.problem)
                rows.append(("状態", title, "bad"))
                r = d.unknown_reason()
                if r:
                    rows.append(("原因", f"機器との通信で「{r}」", "bad"))
                rows.append(("対処", hint, "hint"))
            else:
                rows.append(("状態", "正常に動作しています", "good"))
            cat = d.category + (f" — {d.category_detail}" if d.category_detail else "")
            rows.append(("種類", cat, ""))
            if d.vendor_name:
                rows.append(("メーカー", d.vendor_name, ""))
            u = d.usb
            if u:
                spd = u.speed_label
                if u.usb_version:
                    v = u.usb_version if u.usb_version.upper().startswith("USB") else f"USB {u.usb_version}"
                    spd += f"（{v} 対応）"
                rows.append(("速度", spd, ""))
                if d.is_hub:
                    hp = d.hub_ports or u.hub_ports
                    bp = d.hub_bus_powered if d.hub_bus_powered is not None else u.hub_bus_powered
                    rows.append(("ハブ", (f"{hp} ポート" if hp else "") +
                                 ("・バスパワー（電源なし）" if bp else "・セルフパワー（電源あり）" if bp is False else ""), ""))
                elif u.max_power_ma:
                    rows.append(("電力", f"{u.max_power_ma} mA" +
                                 ("（自己給電）" if u.self_powered else ""), ""))
                ifs = [x for x in u.unique_ifaces]
                if ifs and not d.is_hub and len(ifs) > 1:
                    rows.append(("機能", f"{len(ifs)} 個のインターフェース", ""))
            if d.service or d.driver_provider:
                drv = d.service or ""
                if d.driver_provider:
                    drv += f"（{d.driver_provider} {d.driver_version}）"
                rows.append(("ドライバー", drv.strip(), ""))
            if d.last_arrival:
                rows.append(("接続した日時", d.last_arrival.strftime("%Y-%m-%d %H:%M"), "k"))
            for w in ([] if d.has_problem else self.app._warnings(d)):
                rows.append(("注意", w, "warn"))
            for key, val, tg in rows:
                if not val:
                    continue
                t.insert("end", f"{ind}{key}: ", "k")
                t.insert("end", f"{val}\n", tg)
        if ch:
            t.insert("end", "\n機器名をクリックすると、その機器だけの詳しい情報と修復ボタンが使えます。\n", "k")


def _short_ctrl(name: str) -> str:
    n = name.replace(" (Microsoft)", "").replace("eXtensible Host Controller", "xHCI")
    return n.split("  [")[0]
