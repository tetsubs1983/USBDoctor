"""USB ハブ経由で機器の生情報 (ディスクリプタ・速度・ポート状態) を読み取る.

デバイスマネージャーでは見えない、機器自身が報告する情報を取得する。
エラーで止まっている機器でも、ハブが保持している情報 (接続状態・速度・
デバイスディスクリプタ) は取得できることが多い。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
from dataclasses import dataclass, field

import usb_core as uc

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.CreateFileW.restype = wt.HANDLE
k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
k32.CloseHandle.argtypes = [wt.HANDLE]

cfg = uc.cfg
cfg.CM_Get_Device_Interface_List_SizeW.argtypes = [ctypes.POINTER(wt.ULONG), ctypes.POINTER(uc.GUID), wt.LPCWSTR, wt.ULONG]
cfg.CM_Get_Device_Interface_ListW.argtypes = [ctypes.POINTER(uc.GUID), wt.LPCWSTR, ctypes.c_void_p, wt.ULONG, wt.ULONG]

GUID_DEVINTERFACE_USB_HUB = uc.GUID.from_str("{f18a0e88-c30c-11d0-8815-00a0c906bed8}")
INVALID_HANDLE = wt.HANDLE(-1).value
GENERIC_WRITE = 0x40000000
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3

IOCTL_GET_NODE_INFORMATION = 0x220408
IOCTL_GET_DESCRIPTOR = 0x220410
IOCTL_GET_CONN_INFO_EX = 0x220448
IOCTL_GET_HUB_INFO_EX = 0x220454
IOCTL_GET_PORT_CONNECTOR = 0x220458
IOCTL_GET_CONN_INFO_EX_V2 = 0x22045C

SPEEDS = {0: "Low Speed (1.5 Mbps / USB 1.x)", 1: "Full Speed (12 Mbps / USB 1.1)",
          2: "High Speed (480 Mbps / USB 2.0)", 3: "SuperSpeed (5 Gbps / USB 3.x)"}
SPEED_SHORT = {0: "1.5M", 1: "12M", 2: "480M", 3: "5G"}

CONN_STATUS = {
    0: ("未接続", ""),
    1: ("接続済み", ""),
    2: ("列挙に失敗", "機器がハブの問い合わせに正しく応答しませんでした。ケーブル・接触・機器の故障が考えられます。"),
    3: ("一般的な障害", "ポートで通信エラーが発生しています。ケーブルや別のポートを試してください。"),
    4: ("過電流を検出", "機器が規定以上の電流を流したためポートが遮断されました。機器またはケーブルの故障、ショートの可能性があります。"),
    5: ("電力不足", "ポートから供給できる電力が足りません。電源付き(セルフパワー)ハブか PC 本体のポートに繋いでください。"),
    6: ("帯域不足", "同じコントローラーの他の機器が帯域を使い切っています。別のコントローラーのポートに移してください。"),
    7: ("ハブの段数が多すぎる", "ハブを多段に繋ぎすぎています。ハブを減らしてください。"),
    8: ("旧式ハブに接続", "高速な機器が USB 1.1 ハブに繋がっています。"),
    9: ("列挙中", "認識処理の途中です。"),
    10: ("リセット中", "ポートをリセットしています。"),
}

CLASS_NAMES = {
    0x00: "インターフェースごとに定義", 0x01: "オーディオ", 0x02: "通信 (CDC)", 0x03: "HID (入力機器)",
    0x05: "物理インターフェース", 0x06: "静止画 (カメラ/スマホ PTP/MTP)", 0x07: "プリンター",
    0x08: "マスストレージ", 0x09: "ハブ", 0x0A: "CDC データ", 0x0B: "スマートカード",
    0x0D: "コンテンツ セキュリティ", 0x0E: "ビデオ", 0x0F: "ヘルスケア", 0x10: "オーディオ/ビデオ",
    0x11: "Billboard (USB-C 代替モード通知)", 0x12: "USB-C ブリッジ", 0xDC: "診断デバイス",
    0xE0: "ワイヤレス コントローラー", 0xEF: "その他 (複合)", 0xFE: "アプリケーション固有",
    0xFF: "ベンダー独自",
}


def iface_name(c: int, s: int, p: int) -> str:
    """インターフェースのクラス/サブクラス/プロトコルを日本語で。"""
    if c == 0x01:
        ver = {0x20: " UAC2.0", 0x30: " UAC3.0"}.get(p, " UAC1.0")
        return {1: "オーディオ制御", 2: "オーディオ ストリーム", 3: "MIDI"}.get(s, "オーディオ") + (ver if s in (1, 2) else "")
    if c == 0x02:
        return {2: "シリアル (CDC-ACM)", 6: "イーサネット (CDC-ECM)", 0x0D: "ネットワーク (CDC-NCM)",
                0x0E: "モバイル通信 (MBIM)"}.get(s, "通信 (CDC)")
    if c == 0x03:
        if s == 1 and p == 1:
            return "HID キーボード"
        if s == 1 and p == 2:
            return "HID マウス"
        return "HID (入力/制御)"
    if c == 0x08:
        cmd = {6: "SCSI", 2: "ATAPI", 4: "フロッピー (UFI)", 5: "SFF-8070i"}.get(s, f"サブクラス {s}")
        tr = {0x50: "BOT", 0x62: "UAS 高速転送", 0x00: "CBI", 0x01: "CBI"}.get(p, f"プロトコル {p}")
        return f"マスストレージ ({cmd} / {tr})"
    if c == 0x09:
        return {0: "ハブ (USB 1.1)", 1: "ハブ (USB 2.0 Single-TT)", 2: "ハブ (USB 2.0 Multi-TT)",
                3: "ハブ (USB 3.x)"}.get(p, "ハブ")
    if c == 0x0E:
        return {1: "ビデオ制御", 2: "ビデオ ストリーム"}.get(s, "ビデオ")
    if c == 0xE0:
        if s == 1 and p == 1:
            return "Bluetooth"
        if s == 1 and p == 3:
            return "RNDIS (ネットワーク)"
        return "ワイヤレス"
    if c == 0xEF and s == 4 and p == 1:
        return "RNDIS (ネットワーク)"
    if c == 0xFE:
        return {1: "ファームウェア更新 (DFU)", 2: "IrDA ブリッジ", 3: "計測器 (USBTMC)"}.get(s, "アプリケーション固有")
    return CLASS_NAMES.get(c, f"クラス 0x{c:02X}")


@dataclass
class Interface:
    number: int
    alt: int
    cls: int
    sub: int
    proto: int
    name: str = ""
    ep_in: int = 0
    ep_out: int = 0
    channels_in: int = 0
    channels_out: int = 0
    string: str = ""

    @property
    def label(self) -> str:
        if self.cls == 0x09:
            return "ハブ"
        return iface_name(self.cls, self.sub, self.proto)


@dataclass
class UsbPortInfo:
    hub_id: str = ""
    port: int = 0
    conn_status: int = -1
    speed: int = -1
    is_hub: bool = False
    address: int = 0
    open_pipes: int = 0
    # デバイスディスクリプタ
    bcd_usb: int = 0
    dev_class: int = 0
    dev_sub: int = 0
    dev_proto: int = 0
    vid: int = 0
    pid: int = 0
    bcd_device: int = 0
    num_configs: int = 0
    manufacturer: str = ""
    product: str = ""
    serial: str = ""
    # コンフィグ
    max_power_ma: int = 0
    self_powered: bool | None = None
    remote_wakeup: bool | None = None
    interfaces: list[Interface] = field(default_factory=list)
    config_ok: bool = False
    # V2 / ポート
    ss_capable: bool | None = None
    ss_operating: bool | None = None
    ssp_capable: bool | None = None
    ssp_operating: bool | None = None
    port_user_connectable: bool | None = None
    port_type_c: bool | None = None
    port_debug: bool | None = None
    companion: bool | None = None
    # ハブ自身
    hub_ports: int = 0
    hub_bus_powered: bool | None = None
    hub_usb3: bool | None = None

    @property
    def usb_version(self) -> str:
        if not self.bcd_usb:
            return ""
        maj, mi = self.bcd_usb >> 8, (self.bcd_usb >> 4) & 0xF
        sub = self.bcd_usb & 0xF
        return f"USB {maj}.{mi}" + (f".{sub}" if sub else "")

    @property
    def speed_label(self) -> str:
        if self.speed < 0:
            return ""
        if self.ssp_operating:
            return "SuperSpeed+ (10 Gbps 以上 / USB 3.1 Gen2 以降)"
        return SPEEDS.get(self.speed, f"速度 {self.speed}")

    @property
    def speed_short(self) -> str:
        if self.ssp_operating:
            return "10G+"
        return SPEED_SHORT.get(self.speed, "")

    @property
    def unique_ifaces(self) -> list[Interface]:
        """代替設定をまとめたインターフェース一覧 (番号ごとに1つ, 端点/ch は最大値)."""
        out: dict[int, Interface] = {}
        for i in self.interfaces:
            cur = out.get(i.number)
            if cur is None:
                out[i.number] = Interface(i.number, 0, i.cls, i.sub, i.proto, i.name, i.ep_in, i.ep_out,
                                          i.channels_in, i.channels_out, i.string)
            else:
                if i.cls == 0x08 and i.proto == 0x62:
                    cur.proto = 0x62  # 代替設定に UAS があれば UAS 対応
                cur.ep_in = max(cur.ep_in, i.ep_in)
                cur.ep_out = max(cur.ep_out, i.ep_out)
                cur.channels_in = max(cur.channels_in, i.channels_in)
                cur.channels_out = max(cur.channels_out, i.channels_out)
                cur.string = cur.string or i.string
        return [out[k] for k in sorted(out)]

    @property
    def speed_warning(self) -> str:
        if self.ss_capable and self.ss_operating is False:
            return ("USB 3.x 対応機器ですが USB 2.0 以下の速度で動作しています。"
                    "ケーブル・ポート・途中のハブが USB 2.0 の可能性があります（奥まで挿し直す、青い/SS 表記のポートに挿すなど）。")
        if self.ssp_capable and self.ssp_operating is False and self.ss_operating:
            return "10 Gbps 以上に対応していますが 5 Gbps で動作しています（ポートかケーブルが Gen1 の可能性）。"
        return ""


# ------------------------------------------------------------------ 低レベル
def _hub_path(hub_instance_id: str) -> str | None:
    size = wt.ULONG()
    g = uc.GUID.from_buffer_copy(bytes(GUID_DEVINTERFACE_USB_HUB))
    if cfg.CM_Get_Device_Interface_List_SizeW(ctypes.byref(size), ctypes.byref(g), hub_instance_id, 0) != 0:
        return None
    if size.value <= 1:
        return None
    buf = ctypes.create_unicode_buffer(size.value)
    if cfg.CM_Get_Device_Interface_ListW(ctypes.byref(g), hub_instance_id, buf, size.value, 0) != 0:
        return None
    paths = [p for p in buf[: size.value].split("\0") if p]
    return paths[0] if paths else None


class Hub:
    def __init__(self, instance_id: str):
        self.instance_id = instance_id
        self.h = None
        path = _hub_path(instance_id)
        if path:
            h = k32.CreateFileW(path, GENERIC_WRITE, FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
            if h and h != INVALID_HANDLE:
                self.h = h

    def close(self):
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None

    def ioctl(self, code: int, inbuf: bytes, outlen: int) -> bytes | None:
        if not self.h:
            return None
        ib = ctypes.create_string_buffer(inbuf, max(len(inbuf), outlen))
        ret = wt.DWORD()
        ok = k32.DeviceIoControl(self.h, code, ib, len(inbuf), ib, max(len(inbuf), outlen), ctypes.byref(ret), None)
        if not ok:
            return None
        return ib.raw[: ret.value]

    def descriptor(self, port: int, dtype: int, index: int = 0, lang: int = 0, length: int = 255) -> bytes | None:
        hdr = struct.pack("<IBBHHH", port, 0x80, 6, (dtype << 8) | index, lang, length)
        r = self.ioctl(IOCTL_GET_DESCRIPTOR, hdr + b"\0" * length, 12 + length)
        if not r or len(r) <= 12:
            return None
        return r[12:]

    def string(self, port: int, index: int, lang: int) -> str:
        if not index:
            return ""
        d = self.descriptor(port, 3, index, lang)
        if not d or len(d) < 2 or d[1] != 3:
            return ""
        n = min(d[0], len(d))
        return d[2:n].decode("utf-16-le", "replace").strip("\0 ").strip()

    def node_info(self) -> tuple[int, bool | None]:
        r = self.ioctl(IOCTL_GET_NODE_INFORMATION, b"\0" * 76, 76)
        if not r or len(r) < 76:
            return 0, None
        nports = r[6]
        bus_powered = bool(r[75])
        return nports, bus_powered

    def hub_type_usb3(self) -> bool | None:
        r = self.ioctl(IOCTL_GET_HUB_INFO_EX, b"\0" * 128, 128)
        if not r or len(r) < 4:
            return None
        return struct.unpack_from("<I", r, 0)[0] == 3  # Usb30Hub


# ------------------------------------------------------------------ 解析
def _parse_config(d: bytes, info: UsbPortInfo, hub: Hub, port: int, lang: int):
    if len(d) < 9 or d[1] != 2:
        return
    attrs, maxp = d[7], d[8]
    info.self_powered = bool(attrs & 0x40)
    info.remote_wakeup = bool(attrs & 0x20)
    info.max_power_ma = maxp * (8 if info.speed >= 3 else 2)
    pos = 0
    cur: Interface | None = None
    while pos + 2 <= len(d):
        ln, ty = d[pos], d[pos + 1]
        if ln < 2:
            break
        blk = d[pos: pos + ln]
        if ty == 4 and ln >= 9:  # INTERFACE
            cur = Interface(blk[2], blk[3], blk[5], blk[6], blk[7])
            cur.string = hub.string(port, blk[8], lang) if blk[8] and lang else ""
            info.interfaces.append(cur)
        elif ty == 5 and ln >= 7 and cur is not None:  # ENDPOINT
            addr, attr = blk[2], blk[3]
            usage = (attr >> 4) & 0x3
            if usage == 1 and (attr & 0x3) == 1:
                pass  # アイソクロナス フィードバック EP は数えない
            elif addr & 0x80:
                cur.ep_in += 1
            else:
                cur.ep_out += 1
        elif ty == 0x24 and cur is not None and cur.cls == 1 and cur.sub == 2:  # CS_INTERFACE (Audio Streaming)
            sub = blk[2] if ln > 2 else 0
            ch = 0
            if cur.proto == 0x20 and sub == 1 and ln >= 11:  # UAC2 AS_GENERAL
                ch = blk[10]
            elif cur.proto != 0x20 and sub == 2 and ln >= 5:  # UAC1 FORMAT_TYPE
                ch = blk[4]
            if ch:
                setattr(cur, "_ch", max(getattr(cur, "_ch", 0), ch))
        pos += ln
    # ストリーム方向に合わせて ch を振り分け
    for i in info.interfaces:
        ch = getattr(i, "_ch", 0)
        if ch:
            if i.ep_in and not i.ep_out:
                i.channels_in = ch
            elif i.ep_out:
                i.channels_out = ch
    info.config_ok = True


def read_port(hub: Hub, port: int, want_strings: bool = True) -> UsbPortInfo | None:
    info = UsbPortInfo(hub_id=hub.instance_id, port=port)
    r = hub.ioctl(IOCTL_GET_CONN_INFO_EX, struct.pack("<I", port) + b"\0" * 508, 512)
    if not r or len(r) < 35:
        return None
    dd = r[4:22]
    (_, _, info.bcd_usb, info.dev_class, info.dev_sub, info.dev_proto, _, info.vid, info.pid,
     info.bcd_device, i_man, i_prod, i_ser, info.num_configs) = struct.unpack("<BBHBBBBHHHBBBB", dd)
    info.speed = r[23]
    info.is_hub = bool(r[24])
    info.address = struct.unpack_from("<H", r, 25)[0]
    info.open_pipes = struct.unpack_from("<I", r, 27)[0]
    info.conn_status = struct.unpack_from("<I", r, 31)[0]

    v2 = hub.ioctl(IOCTL_GET_CONN_INFO_EX_V2, struct.pack("<IIII", port, 16, 0x7, 0), 16)
    if v2 and len(v2) >= 16:
        fl = struct.unpack_from("<I", v2, 12)[0]
        info.ss_operating = bool(fl & 1)
        info.ss_capable = bool(fl & 2)
        info.ssp_operating = bool(fl & 4)
        info.ssp_capable = bool(fl & 8)
        if info.conn_status != 1:
            info.ss_operating = info.ssp_operating = None
        elif info.ss_operating and info.speed < 3:
            info.speed = 3  # 旧 IOCTL は SuperSpeed を High Speed と返すため補正

    pc = hub.ioctl(IOCTL_GET_PORT_CONNECTOR, struct.pack("<I", port) + b"\0" * 508, 512)
    if pc and len(pc) >= 12:
        props = struct.unpack_from("<I", pc, 8)[0]
        info.port_user_connectable = bool(props & 1)
        info.port_debug = bool(props & 2)
        info.companion = bool(props & 4)
        info.port_type_c = bool(props & 8)

    if info.conn_status == 1 and info.vid and want_strings:
        lang = 0
        ld = hub.descriptor(port, 3, 0, 0)
        if ld and len(ld) >= 4 and ld[1] == 3:
            lang = struct.unpack_from("<H", ld, 2)[0]
        if lang:
            info.manufacturer = hub.string(port, i_man, lang)
            info.product = hub.string(port, i_prod, lang)
            info.serial = hub.string(port, i_ser, lang)
        hdr = hub.descriptor(port, 2, 0, 0, 9)
        if hdr and len(hdr) >= 4 and hdr[1] == 2:
            total = min(struct.unpack_from("<H", hdr, 2)[0], 4096)
            full = hub.descriptor(port, 2, 0, 0, total)
            if full:
                _parse_config(full, info, hub, port, lang)
    return info


# ------------------------------------------------------------------ 収集
_cache: dict[tuple, UsbPortInfo] = {}


def _port_of(location: str) -> int:
    # "Port_#0003.Hub_#0012"
    try:
        return int(location.split(".")[0].split("#")[1])
    except (IndexError, ValueError):
        return 0


def collect(devices: dict[str, "uc.UsbDevice"]) -> None:
    """接続中の USB 機器それぞれに .usb (UsbPortInfo) を付与する。"""
    hubs: dict[str, Hub] = {}

    def hub(iid: str) -> Hub:
        k = iid.upper()
        if k not in hubs:
            hubs[k] = Hub(iid)
        return hubs[k]

    try:
        for k, d in devices.items():
            if not d.present or not k.startswith("USB\\") or "&MI_" in k:
                continue
            # ハブ自身の情報 (ポート数, 給電方式)
            if d.is_hub:
                h = hub(d.instance_id)
                if h.h:
                    d.hub_ports, d.hub_bus_powered = h.node_info()
                    d.hub_usb3 = h.hub_type_usb3()
            port = _port_of(d.location)
            if not port or not d.parent:
                continue
            ck = (k, d.last_arrival, d.problem)
            if ck in _cache:
                d.usb = _cache[ck]
                continue
            h = hub(d.parent)
            if not h.h:
                continue
            info = read_port(h, port, want_strings=True)
            if info:
                d.usb = info
                _cache[ck] = info
    finally:
        for h in hubs.values():
            h.close()


IOCTL_USB_HUB_CYCLE_PORT = 0x220444


def cycle_port(hub_instance_id: str, port: int) -> tuple[bool, str]:
    """ハブの 1 ポートだけを電気的にリセット (抜き差し相当)。同じハブの他の機器には影響しない。"""
    h = Hub(hub_instance_id)
    if not h.h:
        return False, "ハブを開けませんでした（管理者権限が必要です）"
    try:
        r = h.ioctl(IOCTL_USB_HUB_CYCLE_PORT, struct.pack("<II", port, 0), 8)
        if r is None:
            err = ctypes.get_last_error()
            msg = {5: "管理者権限が必要です", 1: "このハブ/ポートはポート単体のリセットに対応していません",
                   50: "このハブはポート単体のリセットに対応していません"}.get(err, ctypes.FormatError(err).strip())
            return False, f"ポートのリセットに失敗しました ({msg})"
        return True, f"ポート {port} をリセットしました（抜き差しと同じ効果）"
    finally:
        h.close()


def port_of(dev) -> int:
    return _port_of(dev.location)


def port_history(devices: dict[str, "uc.UsbDevice"], dev: "uc.UsbDevice") -> list["uc.UsbDevice"]:
    """同じハブ・同じポートに過去に繋がっていた機器 (新しい順)."""
    out = []
    for d in devices.values():
        if d is dev or d.present or "&MI_" in d.instance_id.upper():
            continue
        if not d.instance_id.upper().startswith("USB\\"):
            continue
        if d.location == dev.location and d.parent.upper() == dev.parent.upper() and d.vid != "0000":
            out.append(d)
    out.sort(key=lambda x: x.last_arrival.timestamp() if x.last_arrival else 0, reverse=True)
    return out
