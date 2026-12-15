"""マザーボード上の物理端子の把握.

Windows から分かること
  - USB コントローラー → ルートハブ → ポート番号
  - ポートの対応規格 (USB2 / USB3)、Type-C か、ユーザーが挿せる端子か
  - 同じ物理端子の USB2 側と USB3 側の対応 (コンパニオン / ACPI _PLD のグループ位置)
分からないこと
  - 端子がケースのどこにあるか (多くの BIOS は位置情報を入れていない)
    → ユーザーの画像上に「抜き差しで特定 → クリックで配置」して学習・保存する
"""
from __future__ import annotations

import json
import os
import re
import struct
from dataclasses import dataclass, field

import usb_core as uc
import usb_info as ui

PLD_KEY = uc._key("540b947e-8b40-45bc-a8a2-6a0b894cbda2", 9)


@dataclass
class RootPort:
    ctrl_id: str
    ctrl_name: str
    hub_id: str
    port: int
    proto: int = 0          # bit0=USB1.1 bit1=USB2 bit2=USB3
    type_c: bool = False
    connectable: bool = True
    companion: int = 0
    grp: int = 0            # ACPI _PLD グループ位置 (同じ物理端子なら同じ値)
    status: int = -1
    device: str = ""        # 直接つながっている機器のインスタンス ID

    @property
    def key(self) -> str:
        return f"{self.hub_id.upper()}|{self.port}"

    @property
    def usb3(self) -> bool:
        return bool(self.proto & 4)


@dataclass
class Connector:
    id: str
    ports: list[RootPort]
    label: str = ""
    x: float | None = None
    y: float | None = None
    devices: list[str] = field(default_factory=list)   # 直接つながる機器
    number: int = 0

    @property
    def ctrl_id(self) -> str:
        return self.ports[0].ctrl_id

    @property
    def ctrl_name(self) -> str:
        return self.ports[0].ctrl_name

    @property
    def type_c(self) -> bool:
        return any(p.type_c for p in self.ports)

    @property
    def usb3(self) -> bool:
        return any(p.usb3 for p in self.ports)

    @property
    def usb2(self) -> bool:
        return any(p.proto & 2 for p in self.ports)

    @property
    def connectable(self) -> bool:
        return any(p.connectable for p in self.ports)

    @property
    def kind(self) -> str:
        shape = "Type-C" if self.type_c else "Type-A"
        if self.usb3 and self.usb2:
            spd = "USB 3.x"
        elif self.usb3:
            spd = "USB 3.x (2.0 側未確認)"
        else:
            spd = "USB 2.0"
        if not self.connectable:
            return f"内部接続 ({spd})"
        return f"{shape} {spd}"

    @property
    def port_text(self) -> str:
        return " + ".join(f"ポート{p.port}{'(USB3)' if p.usb3 else '(USB2)'}" for p in self.ports)

    @property
    def keys(self) -> list[str]:
        return [p.key for p in self.ports]


# ---------------------------------------------------------------- ボード情報
def board_info() -> tuple[str, str]:
    rc, out = uc._ps("$b=Get-CimInstance Win32_BaseBoard; \"$($b.Manufacturer)`t$($b.Product)\"", timeout=30)
    line = out.strip().splitlines()[-1] if out.strip() else ""
    if "\t" in line:
        m, p = line.split("\t", 1)
        return m.strip(), p.strip()
    return "", ""


def manual_search_url(maker: str, model: str) -> str:
    from urllib.parse import quote
    m = maker.lower()
    if "asus" in m:
        return f"https://www.asus.com/search/?searchType=support&searchKey={quote(model)}"
    if "micro-star" in m or "msi" in m:
        return f"https://www.msi.com/search/{quote(model)}"
    if "gigabyte" in m:
        return f"https://www.gigabyte.com/Search?kw={quote(model)}"
    if "asrock" in m:
        return f"https://www.asrock.com/search/index.asp?Keyword={quote(model)}"
    return f"https://www.bing.com/search?q={quote(maker + ' ' + model + ' manual rear I/O')}"


# ---------------------------------------------------------------- 保存
def _safe(s: str) -> str:
    return re.sub(r"[^\w\-]+", "_", s).strip("_")[:60] or "board"


def map_dir() -> str:
    base = os.environ.get("USBDOCTOR_DATA") or os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                                                            "USBDoctor")
    d = os.path.join(base, "port_maps")
    os.makedirs(d, exist_ok=True)
    return d


class PortMap:
    """ボードごとの学習データ (端子のまとまり・名前・画像上の位置・画像)."""

    def __init__(self, board: str):
        self.board = board
        self.path = os.path.join(map_dir(), _safe(board) + ".json")
        self.groups: list[dict] = []     # {"ports":[key...], "label":str, "x":float, "y":float}
        self.image: str = ""
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                self.groups = data.get("groups", [])
                self.image = data.get("image", "")
            except (OSError, ValueError):
                pass

    def save(self):
        data = {"board": self.board, "image": self.image, "groups": self.groups}
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)

    def group_of(self, key: str) -> dict | None:
        for g in self.groups:
            if key in g.get("ports", []):
                return g
        return None

    def link(self, keys: list[str]) -> dict:
        """keys を同じ物理端子として結び付ける (既存グループはまとめる)."""
        found = [g for g in self.groups if set(g.get("ports", [])) & set(keys)]
        if not found:
            g = {"ports": list(dict.fromkeys(keys))}
            self.groups.append(g)
            return g
        base = found[0]
        for g in found[1:]:
            base["ports"] += g.get("ports", [])
            for k in ("label", "x", "y"):
                if base.get(k) in (None, "") and g.get(k) not in (None, ""):
                    base[k] = g[k]
            self.groups.remove(g)
        base["ports"] = list(dict.fromkeys(base["ports"] + keys))
        return base

    def set_pos(self, keys: list[str], x: float | None, y: float | None):
        g = self.link(keys)
        g["x"], g["y"] = x, y

    def set_label(self, keys: list[str], label: str):
        g = self.link(keys)
        g["label"] = label

    def unlink(self, keys: list[str]):
        g = self.group_of(keys[0])
        if g:
            self.groups.remove(g)
            for k in keys:
                self.groups.append({"ports": [k], "label": g.get("label", "") if k == keys[0] else ""})


# ---------------------------------------------------------------- 走査
def _pld_group(instance_id: str) -> int:
    dn = uc._locate(instance_id)
    if dn is None:
        return 0
    v = uc._get_prop(dn, PLD_KEY)
    if isinstance(v, (bytes, bytearray)) and len(v) >= 12:
        bits = int.from_bytes(bytes(v[:16]).ljust(16, b"\0"), "little")
        return (bits >> 87) & 0xFF
    return 0


def scan_root_ports(devs: dict[str, uc.UsbDevice]) -> list[RootPort]:
    out: list[RootPort] = []
    roots = [d for d in devs.values() if d.present and "ROOT_HUB" in d.instance_id.upper()]
    for r in roots:
        ctrl = devs.get(r.parent.upper())
        cname = ctrl.display_name if ctrl else r.parent
        h = ui.Hub(r.instance_id)
        if not h.h:
            continue
        try:
            n, _ = h.node_info()
            for p in range(1, n + 1):
                pc = h.ioctl(ui.IOCTL_GET_PORT_CONNECTOR, struct.pack("<I", p) + b"\0" * 508, 512)
                v2 = h.ioctl(ui.IOCTL_GET_CONN_INFO_EX_V2, struct.pack("<IIII", p, 16, 7, 0), 16)
                proto = struct.unpack_from("<I", v2, 8)[0] if v2 and len(v2) >= 12 else 0
                if not pc or proto == 0:
                    continue  # 実在しないポート
                props = struct.unpack_from("<I", pc, 8)[0]
                comp = struct.unpack_from("<H", pc, 14)[0] if len(pc) >= 16 else 0
                ci = h.ioctl(ui.IOCTL_GET_CONN_INFO_EX, struct.pack("<I", p) + b"\0" * 508, 512)
                status = struct.unpack_from("<I", ci, 31)[0] if ci and len(ci) >= 35 else -1
                rp = RootPort(ctrl_id=r.parent, ctrl_name=cname, hub_id=r.instance_id, port=p, proto=proto,
                              type_c=bool(props & 8), connectable=bool(props & 1), companion=comp, status=status)
                dev = next((d for d in devs.values() if d.present and d.parent.upper() == r.instance_id.upper()
                            and "&MI_" not in d.instance_id.upper() and ui.port_of(d) == p), None)
                if dev:
                    rp.device = dev.instance_id
                    rp.grp = _pld_group(dev.instance_id)
                out.append(rp)
        finally:
            h.close()
    return out


def build_connectors(ports: list[RootPort], pmap: PortMap) -> list[Connector]:
    """ポートを物理端子にまとめる (保存済みの学習 + コンパニオン + PLD)."""
    by_key = {p.key: p for p in ports}
    changed = False
    # 1) 確実な対応を学習データに記録 (一度分かれば機器を抜いても覚えている)
    for p in ports:
        if p.companion:
            ck = f"{p.hub_id.upper()}|{p.companion}"
            if ck in by_key and not _same_group(pmap, p.key, ck):
                pmap.link([p.key, ck])
                changed = True
    by_grp: dict[tuple, list[str]] = {}
    for p in ports:
        if p.grp:
            by_grp.setdefault((p.hub_id.upper(), p.grp), []).append(p.key)
    for keys in by_grp.values():
        if len(keys) > 1 and not all(_same_group(pmap, keys[0], k) for k in keys[1:]):
            pmap.link(keys)
            changed = True
    if changed:
        pmap.save()

    # 2) まとめる
    used: set[str] = set()
    conns: list[Connector] = []
    for p in ports:
        if p.key in used:
            continue
        g = pmap.group_of(p.key)
        keys = [k for k in (g["ports"] if g else [p.key]) if k in by_key]
        if p.key not in keys:
            keys.append(p.key)
        members = sorted((by_key[k] for k in keys), key=lambda x: (not (x.proto & 2), x.port))
        used.update(keys)
        c = Connector(id=members[0].key, ports=members, label=(g or {}).get("label", ""),
                      x=(g or {}).get("x"), y=(g or {}).get("y"))
        c.devices = [m.device for m in members if m.device]
        conns.append(c)
    # 3) 番号付け: コントローラー順 → 外部端子 → ポート番号
    ctrl_order = {cid: i for i, cid in enumerate(dict.fromkeys(c.ctrl_id for c in conns))}
    conns.sort(key=lambda c: (ctrl_order[c.ctrl_id], not c.connectable, min(p.port for p in c.ports)))
    for i, c in enumerate(conns, 1):
        c.number = i
    return conns


def _same_group(pmap: PortMap, a: str, b: str) -> bool:
    g = pmap.group_of(a)
    return bool(g and b in g.get("ports", []))


def root_port_key(devs: dict[str, uc.UsbDevice], dev: uc.UsbDevice) -> str | None:
    """機器がどのルートポート (= マザーボード側の端子) 配下にいるか."""
    cur = dev
    guard = 0
    while cur and guard < 12:
        parent = devs.get(cur.parent.upper())
        if parent and "ROOT_HUB" in parent.instance_id.upper():
            p = ui.port_of(cur)
            return f"{parent.instance_id.upper()}|{p}" if p else None
        cur = parent
        guard += 1
    return None


def downstream(devs: dict[str, uc.UsbDevice], iid: str, depth: int = 0) -> list[tuple[int, uc.UsbDevice]]:
    """ハブ配下の USB 機器 (インターフェース等は除く) を階層付きで."""
    out = []
    if depth > 6:
        return out
    for d in sorted(devs.values(), key=lambda x: x.location):
        if d.present and d.parent.upper() == iid.upper() and d.instance_id.upper().startswith("USB\\") \
                and "&MI_" not in d.instance_id.upper():
            out.append((depth, d))
            out += downstream(devs, d.instance_id, depth + 1)
    return out
