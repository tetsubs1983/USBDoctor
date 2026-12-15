"""USB デバイス情報の取得と修復操作 (Windows cfgmgr32 / pnputil)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime as _dt
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field

cfg = ctypes.WinDLL("cfgmgr32")

CR_SUCCESS = 0
CR_BUFFER_SMALL = 0x1A
CR_NO_SUCH_DEVINST = 0x0D
CR_NO_SUCH_VALUE = 0x25

CM_GETIDLIST_FILTER_ENUMERATOR = 0x1
CM_LOCATE_DEVNODE_NORMAL = 0x0
CM_LOCATE_DEVNODE_PHANTOM = 0x1
CM_REENUMERATE_SYNCHRONOUS = 0x1

DN_HAS_PROBLEM = 0x00000400
DN_STARTED = 0x00000008
DN_DISABLEABLE = 0x00002000
DN_REMOVABLE = 0x00004000

DEVPROP_TYPE_STRING = 0x12
DEVPROP_TYPE_STRING_LIST = 0x2012
DEVPROP_TYPE_UINT32 = 0x07
DEVPROP_TYPE_INT32 = 0x06
DEVPROP_TYPE_FILETIME = 0x10
DEVPROP_TYPE_GUID = 0x0D
DEVPROP_TYPE_BOOLEAN = 0x11
DEVPROP_TYPE_NTSTATUS = 0x13

USB_CLASS_GUID = "{36fc9e60-c465-11cf-8056-444553540000}"


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_str(cls, s: str) -> "GUID":
        u = uuid.UUID(s)
        g = cls()
        ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
        return g

    def __str__(self) -> str:
        return "{" + str(uuid.UUID(bytes_le=bytes(self))) + "}"


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.ULONG)]


def _key(guid: str, pid: int) -> DEVPROPKEY:
    return DEVPROPKEY(GUID.from_str(guid), pid)


_G_DEV = "a45c254e-df1c-4efd-8020-67d146a850e0"
_G_DEV2 = "540b947e-8b40-45bc-a8a2-6a0b894cbda2"
_G_NODE = "4340a6c5-93fa-4706-972c-7b648008a5a7"
_G_DRV = "a8b865dd-2e3d-4094-ad97-e593a70c75d6"
_G_TIME = "83da6326-97a6-4088-9453-a1923f573b29"

KEYS = {
    "DeviceDesc": _key(_G_DEV, 2),
    "Service": _key(_G_DEV, 6),
    "Class": _key(_G_DEV, 9),
    "ClassGuid": _key(_G_DEV, 10),
    "Manufacturer": _key(_G_DEV, 13),
    "FriendlyName": _key(_G_DEV, 14),
    "LocationInfo": _key(_G_DEV, 15),
    "LocationPaths": _key(_G_DEV, 37),
    "HardwareIds": _key(_G_DEV, 3),
    "CompatibleIds": _key(_G_DEV, 4),
    "BusReportedDeviceDesc": _key(_G_DEV2, 4),
    "Parent": _key(_G_NODE, 8),
    "ProblemStatus": _key(_G_NODE, 12),
    "DriverDate": _key(_G_DRV, 2),
    "DriverVersion": _key(_G_DRV, 3),
    "DriverInfPath": _key(_G_DRV, 5),
    "DriverProvider": _key(_G_DRV, 9),
    "LastArrivalDate": _key(_G_TIME, 102),
    "LastRemovalDate": _key(_G_TIME, 103),
}

cfg.CM_Get_Device_ID_List_SizeW.argtypes = [ctypes.POINTER(wt.ULONG), wt.LPCWSTR, wt.ULONG]
cfg.CM_Get_Device_ID_ListW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, wt.ULONG, wt.ULONG]
cfg.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(wt.DWORD), wt.LPCWSTR, wt.ULONG]
cfg.CM_Get_DevNode_Status.argtypes = [ctypes.POINTER(wt.ULONG), ctypes.POINTER(wt.ULONG), wt.DWORD, wt.ULONG]
cfg.CM_Get_DevNode_PropertyW.argtypes = [wt.DWORD, ctypes.POINTER(DEVPROPKEY), ctypes.POINTER(wt.ULONG),
                                         ctypes.c_void_p, ctypes.POINTER(wt.ULONG), wt.ULONG]
cfg.CM_Get_Child.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, wt.ULONG]
cfg.CM_Get_Sibling.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, wt.ULONG]
cfg.CM_Get_Device_IDW.argtypes = [wt.DWORD, ctypes.c_void_p, wt.ULONG, wt.ULONG]
cfg.CM_Reenumerate_DevNode.argtypes = [wt.DWORD, wt.ULONG]


# ---------------------------------------------------------------- 問題コード
PROBLEMS: dict[int, tuple[str, str]] = {
    1: ("構成が正しくありません (コード 1)", "ドライバーの再インストール(削除して再検出)を試してください。"),
    3: ("ドライバーが破損しているかメモリ不足 (コード 3)", "削除して再検出、または PC の再起動を試してください。"),
    10: ("デバイスを開始できません (コード 10)", "デバイス再起動 → 削除して再検出 の順に試してください。改善しない場合はメーカーのドライバーを入れ直してください。"),
    12: ("リソース不足 (コード 12)", "他の USB 機器を外す、別のポート(別コントローラー)に挿すなどを試してください。"),
    14: ("PC の再起動が必要 (コード 14)", "PC を再起動してください。"),
    18: ("ドライバーの再インストールが必要 (コード 18)", "削除して再検出を実行してください。"),
    19: ("レジストリ構成情報が不完全/破損 (コード 19)", "削除して再検出を実行してください。"),
    21: ("デバイスを削除中 (コード 21)", "数秒待ってから更新してください。続く場合は PC を再起動してください。"),
    22: ("デバイスが無効化されています (コード 22)", "「有効化」または「無効→有効」を実行してください。"),
    24: ("デバイスが存在しない/正しく動作していない (コード 24)", "挿し直し、または削除して再検出を試してください。"),
    28: ("ドライバーがインストールされていません (コード 28)", "再スキャンを実行してください。見つからない場合は Windows Update かメーカーサイトからドライバーを入手してください。"),
    29: ("ファームウェアにより無効化 (コード 29)", "BIOS/UEFI 設定で USB が無効化されていないか確認してください。"),
    31: ("ドライバーを読み込めません (コード 31)", "削除して再検出、またはドライバーの更新を試してください。"),
    32: ("ドライバー(サービス)が無効 (コード 32)", "削除して再検出を試してください。"),
    37: ("ドライバーの初期化に失敗 (コード 37)", "削除して再検出、またはドライバーの更新を試してください。"),
    38: ("前回のドライバーがメモリに残っている (コード 38)", "PC を再起動してください。"),
    39: ("ドライバーが破損または見つからない (コード 39)", "削除して再検出、またはドライバーの再インストールを試してください。"),
    40: ("レジストリのサービス情報が不正 (コード 40)", "削除して再検出を試してください。"),
    41: ("ドライバーは読み込まれたがハードウェアが見つからない (コード 41)", "削除して再検出を試してください。"),
    43: ("デバイスが問題を報告して停止 (コード 43)",
         "USB ではケーブル不良・給電不足・接触不良が多い原因です。親ハブ再起動 → 別ポート(PC 背面の直結ポート推奨)・別ケーブルを試してください。"),
    45: ("未接続 (過去に接続された機器)", "現在は接続されていません。"),
    47: ("安全な取り外し待ち (コード 47)", "いったん抜いて挿し直してください。"),
    48: ("ドライバーがブロックされています (コード 48)", "メーカーから新しいドライバーを入手してください。"),
    52: ("ドライバーの署名を検証できません (コード 52)", "署名済みドライバーを入手してください。"),
}

UNKNOWN_DEVICE_HINTS = {
    "0001": "ポートのリセットに失敗",
    "0002": "デバイス記述子の要求に失敗",
    "0003": "セットアドレスに失敗",
    "0004": "アドレスの設定に失敗",
    "0005": "デバイスの列挙に失敗",
    "0006": "リンクが Compliance Mode",
}


def problem_text(code: int) -> tuple[str, str]:
    if code in PROBLEMS:
        return PROBLEMS[code]
    return (f"問題コード {code}", "削除して再検出、または PC の再起動を試してください。")


# ---------------------------------------------------------------- データ
GENERIC_NAMES = {
    "USB Composite Device", "USB 大容量記憶装置", "USB 入力デバイス", "USB Mass Storage Device",
    "USB Input Device", "USB 接続 SCSI (UAS) マス ストレージ デバイス", "USB Attached SCSI (UAS) Mass Storage Device",
    "USB デバイス", "USB Device", "WinUsb デバイス", "WinUsb Device",
}

@dataclass
class UsbDevice:
    instance_id: str
    present: bool = False
    status_flags: int = 0
    problem: int = 0
    name: str = ""
    desc: str = ""
    bus_desc: str = ""
    cls: str = ""
    class_guid: str = ""
    manufacturer: str = ""
    service: str = ""
    location: str = ""
    location_paths: list[str] = field(default_factory=list)
    parent: str = ""
    driver_version: str = ""
    driver_date: str = ""
    driver_provider: str = ""
    driver_inf: str = ""
    problem_status: int = 0
    last_arrival: _dt.datetime | None = None
    last_removal: _dt.datetime | None = None
    vid: str = ""
    pid: str = ""
    is_controller: bool = False
    compat_ids: list[str] = field(default_factory=list)
    usb: object | None = None          # usb_info.UsbPortInfo
    hub_ports: int = 0
    hub_bus_powered: bool | None = None
    hub_usb3: bool | None = None
    category: str = ""                 # 例: "ストレージ"
    category_detail: str = ""          # 例: "USB メモリ (UAS)"
    vendor_name: str = ""
    product_name: str = ""

    @property
    def display_name(self) -> str:
        """Windows の汎用名 (USB Composite Device 等) より、機器が名乗る製品名を優先する。"""
        n = self.name or self.desc or self.instance_id
        prod = (getattr(self.usb, "product", "") if self.usb else "") or self.bus_desc
        prod = " ".join(prod.split())
        if prod and prod not in n and not self.is_hub and not self.is_controller:
            if n in GENERIC_NAMES:
                return f"{prod}  ({n})"
            return f"{n}  [{prod}]"
        return n

    @property
    def is_hub(self) -> bool:
        iid = self.instance_id.upper()
        return "ROOT_HUB" in iid or (self.service or "").upper() in ("USBHUB", "USBHUB3") or \
            "ハブ" in (self.desc or "") or "HUB" in (self.desc or "").upper()

    @property
    def disabled(self) -> bool:
        return self.problem == 22

    @property
    def has_problem(self) -> bool:
        return self.present and self.problem not in (0,)

    @property
    def state_label(self) -> str:
        if not self.present:
            return "未接続"
        if self.problem == 22:
            return "無効"
        if self.problem:
            return "エラー"
        if self.status_flags & DN_STARTED:
            return "正常"
        return "停止"

    @property
    def vidpid(self) -> str:
        return f"{self.vid}:{self.pid}" if self.vid else ""

    def unknown_reason(self) -> str:
        if self.vid == "0000":
            return UNKNOWN_DEVICE_HINTS.get(self.pid, "")
        return ""


def _filetime_to_dt(raw: bytes) -> _dt.datetime | None:
    v = int.from_bytes(raw[:8], "little")
    if v <= 0:
        return None
    try:
        return (_dt.datetime(1601, 1, 1, tzinfo=_dt.timezone.utc) + _dt.timedelta(microseconds=v // 10)).astimezone()
    except OverflowError:
        return None


def _get_prop(dn: int, key: DEVPROPKEY):
    ptype = wt.ULONG()
    size = wt.ULONG(0)
    cr = cfg.CM_Get_DevNode_PropertyW(dn, ctypes.byref(key), ctypes.byref(ptype), None, ctypes.byref(size), 0)
    if cr != CR_BUFFER_SMALL or size.value == 0:
        return None
    buf = (ctypes.c_ubyte * size.value)()
    cr = cfg.CM_Get_DevNode_PropertyW(dn, ctypes.byref(key), ctypes.byref(ptype), buf, ctypes.byref(size), 0)
    if cr != CR_SUCCESS:
        return None
    raw = bytes(buf)
    t = ptype.value
    if t == DEVPROP_TYPE_STRING:
        return raw.decode("utf-16-le", "replace").rstrip("\0")
    if t == DEVPROP_TYPE_STRING_LIST:
        return [s for s in raw.decode("utf-16-le", "replace").split("\0") if s]
    if t in (DEVPROP_TYPE_UINT32, DEVPROP_TYPE_INT32, DEVPROP_TYPE_NTSTATUS):
        return int.from_bytes(raw[:4], "little", signed=False)
    if t == DEVPROP_TYPE_FILETIME:
        return _filetime_to_dt(raw)
    if t == DEVPROP_TYPE_GUID:
        g = GUID.from_buffer_copy(raw[:16])
        return str(g)
    if t == DEVPROP_TYPE_BOOLEAN:
        return raw[:1] != b"\x00"
    return raw


def _id_list(enumerator: str) -> list[str]:
    size = wt.ULONG()
    if cfg.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), enumerator, CM_GETIDLIST_FILTER_ENUMERATOR) != CR_SUCCESS:
        return []
    buf = ctypes.create_unicode_buffer(size.value + 2)
    if cfg.CM_Get_Device_ID_ListW(enumerator, buf, size.value + 2, CM_GETIDLIST_FILTER_ENUMERATOR) != CR_SUCCESS:
        return []
    return [s for s in buf[: size.value].split("\0") if s]


def _locate(instance_id: str, phantom: bool = True) -> int | None:
    dn = wt.DWORD()
    flags = CM_LOCATE_DEVNODE_PHANTOM if phantom else CM_LOCATE_DEVNODE_NORMAL
    if cfg.CM_Locate_DevNodeW(ctypes.byref(dn), instance_id, flags) != CR_SUCCESS:
        return None
    return dn.value


def _device_id(dn: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    if cfg.CM_Get_Device_IDW(dn, buf, 512, 0) != CR_SUCCESS:
        return ""
    return buf.value


def _children(dn: int) -> list[int]:
    out = []
    child = wt.DWORD()
    if cfg.CM_Get_Child(ctypes.byref(child), dn, 0) != CR_SUCCESS:
        return out
    out.append(child.value)
    cur = child.value
    while True:
        sib = wt.DWORD()
        if cfg.CM_Get_Sibling(ctypes.byref(sib), cur, 0) != CR_SUCCESS:
            break
        out.append(sib.value)
        cur = sib.value
    return out


_VIDPID = re.compile(r"VID_([0-9A-F]{4}).*?PID_([0-9A-F]{4})", re.I)


def _read_device(instance_id: str, dn: int) -> UsbDevice:
    d = UsbDevice(instance_id=instance_id)
    st, pb = wt.ULONG(), wt.ULONG()
    cr = cfg.CM_Get_DevNode_Status(ctypes.byref(st), ctypes.byref(pb), dn, 0)
    if cr == CR_SUCCESS:
        d.present = True
        d.status_flags = st.value
        d.problem = pb.value if st.value & DN_HAS_PROBLEM else 0
    else:
        d.present = False
        d.problem = 45

    def s(k):
        v = _get_prop(dn, KEYS[k])
        return v if isinstance(v, str) else ""

    d.name = s("FriendlyName")
    d.desc = s("DeviceDesc")
    d.bus_desc = s("BusReportedDeviceDesc")
    d.cls = s("Class")
    d.class_guid = (s("ClassGuid") or "").lower()
    d.manufacturer = s("Manufacturer")
    d.service = s("Service")
    d.location = s("LocationInfo")
    lp = _get_prop(dn, KEYS["LocationPaths"])
    d.location_paths = lp if isinstance(lp, list) else []
    ci = _get_prop(dn, KEYS["CompatibleIds"])
    d.compat_ids = ci if isinstance(ci, list) else []
    d.parent = s("Parent")
    d.driver_version = s("DriverVersion")
    dd = _get_prop(dn, KEYS["DriverDate"])
    d.driver_date = dd.strftime("%Y-%m-%d") if isinstance(dd, _dt.datetime) else ""
    d.driver_provider = s("DriverProvider")
    d.driver_inf = s("DriverInfPath")
    ps = _get_prop(dn, KEYS["ProblemStatus"])
    d.problem_status = ps if isinstance(ps, int) else 0
    la = _get_prop(dn, KEYS["LastArrivalDate"])
    d.last_arrival = la if isinstance(la, _dt.datetime) else None
    lr = _get_prop(dn, KEYS["LastRemovalDate"])
    d.last_removal = lr if isinstance(lr, _dt.datetime) else None
    m = _VIDPID.search(instance_id)
    if m:
        d.vid, d.pid = m.group(1).upper(), m.group(2).upper()
    return d


def enumerate_usb(include_phantom: bool = True) -> dict[str, UsbDevice]:
    """USB コントローラー・ハブ・機器と、その配下 (ストレージ/HID 等) を列挙する。"""
    devices: dict[str, UsbDevice] = {}

    def add(iid: str, dn: int | None = None):
        key = iid.upper()
        if key in devices:
            return devices[key]
        if dn is None:
            dn = _locate(iid)
            if dn is None:
                return None
        d = _read_device(iid, dn)
        if not d.present and not include_phantom:
            return None
        devices[key] = d
        return d

    # USB ホストコントローラー (PCI 上の USB クラス)
    for iid in _id_list("PCI"):
        dn = _locate(iid, phantom=False)
        if dn is None:
            continue
        cg = _get_prop(dn, KEYS["ClassGuid"])
        if isinstance(cg, str) and cg.lower() == USB_CLASS_GUID:
            d = add(iid, dn)
            if d:
                d.is_controller = True

    for enum in ("USB", "USBSTOR", "UASPSTOR", "HID"):
        for iid in _id_list(enum):
            if enum == "HID" and "VID_" not in iid.upper():
                continue
            add(iid)

    # 接続中機器の子孫 (UAS の SCSI ディスク, スマホの WPD など) も追加
    # (オーディオ端子 MMDEVAPI は種類判定 = 入力/出力の有無 にも使う)
    skip_child = ("BTH", "ROOT\\", "SWD\\DRIVERENUM", "SWD\\MSRRAS")
    stack = [(k, 0) for k, d in devices.items() if d.present and not d.is_controller and not d.is_hub
             and k.startswith(("USB\\", "USBSTOR\\", "UASPSTOR\\"))]
    seen = set()
    while stack:
        k, depth = stack.pop()
        if k in seen or depth > 4:
            continue
        seen.add(k)
        d0 = devices[k]
        if (d0.cls or "").lower() == "bluetooth":
            continue  # Bluetooth アダプター配下 (無線機器) は対象外
        dn = _locate(d0.instance_id, phantom=False)
        if dn is None:
            continue
        for c in _children(dn):
            cid = _device_id(c)
            cu = cid.upper()
            if not cid or cu.startswith(skip_child):
                continue
            if cu not in devices:
                if not add(cid, c):
                    continue
            stack.append((cu, depth + 1))

    # HID が Bluetooth 等 USB 以外の親なら除外
    for k in list(devices):
        d = devices[k]
        if k.startswith("HID\\") and d.present and d.parent and d.parent.upper() not in devices:
            del devices[k]
    return devices


def signature() -> tuple:
    """接続状態の変化検出用の軽量シグネチャ。"""
    sig = []
    for enum in ("USB", "USBSTOR", "HID"):
        for iid in _id_list(enum):
            dn = _locate(iid, phantom=False)
            if dn is None:
                continue
            st, pb = wt.ULONG(), wt.ULONG()
            if cfg.CM_Get_DevNode_Status(ctypes.byref(st), ctypes.byref(pb), dn, 0) == CR_SUCCESS:
                sig.append((iid, st.value & (DN_STARTED | DN_HAS_PROBLEM), pb.value))
    return tuple(sorted(sig))


# ---------------------------------------------------------------- 管理者
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(args: list[str]) -> bool:
    import sys
    exe = sys.executable
    params = subprocess.list2cmdline(args)
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    return r > 32


# ---------------------------------------------------------------- 操作
_NO_WINDOW = 0x08000000


def _decode(b: bytes) -> str:
    for enc in (f"cp{ctypes.windll.kernel32.GetOEMCP()}", "cp932", "utf-8"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", "replace")


def run_cmd(args: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return -1, "タイムアウトしました"
    except FileNotFoundError as e:
        return -1, str(e)
    out = (_decode(p.stdout) + _decode(p.stderr)).strip()
    return p.returncode, out


def pnputil(*args: str, timeout: int = 120) -> tuple[int, str]:
    return run_cmd(["pnputil", *args], timeout=timeout)


def rescan() -> tuple[bool, str]:
    rc, out = pnputil("/scan-devices")
    if rc == 0:
        return True, out or "ハードウェア変更のスキャンが完了しました"
    # フォールバック: API 直接 (権限なしでも動くことがある)
    root = wt.DWORD()
    if cfg.CM_Locate_DevNodeW(ctypes.byref(root), None, 0) == CR_SUCCESS:
        cr = cfg.CM_Reenumerate_DevNode(root.value, CM_REENUMERATE_SYNCHRONOUS)
        if cr == CR_SUCCESS:
            return True, "ハードウェア変更のスキャンが完了しました (API)"
    return False, out


def restart_device(iid: str) -> tuple[bool, str]:
    rc, out = pnputil("/restart-device", iid)
    return rc == 0, out


def disable_device(iid: str) -> tuple[bool, str]:
    rc, out = pnputil("/disable-device", iid)
    return rc == 0, out


def enable_device(iid: str) -> tuple[bool, str]:
    rc, out = pnputil("/enable-device", iid)
    return rc == 0, out


def remove_device(iid: str, subtree: bool = True) -> tuple[bool, str]:
    args = ["/remove-device", iid]
    if subtree:
        args.append("/subtree")
    rc, out = pnputil(*args)
    if rc != 0 and subtree:
        rc, out = pnputil("/remove-device", iid)
    return rc == 0, out


def current_state(iid: str) -> UsbDevice | None:
    dn = _locate(iid)
    if dn is None:
        return None
    return _read_device(iid, dn)


def wait_settle(seconds: float = 2.5):
    time.sleep(seconds)


# ---------------------------------------------------------------- 機器ごとの省電力
def _ps(script: str, timeout: int = 120) -> tuple[int, str]:
    import base64
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8\n$ProgressPreference='SilentlyContinue'\n" + script
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", enc], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return -1, "タイムアウトしました"
    return p.returncode, (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")).strip()


def json_line(out: str):
    """PowerShell 出力から JSON の行を取り出す (進捗表示などのノイズを無視)."""
    import json
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith(("[", "{")):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _psq(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def set_device_power_saving(instance_ids: list[str], allow: bool) -> tuple[bool, str]:
    """「電力の節約のために、コンピューターでこのデバイスの電源をオフにできるようにする」を切り替える。

    WMI (MSPower_DeviceEnable) と、USB 機器のレジストリ (Device Parameters) の両方を設定する。
    """
    ids = ",".join(_psq(i) for i in instance_ids)
    val = "$true" if allow else "$false"
    reg = 1 if allow else 0
    script = f"""
$ids=@({ids}); $n=0; $r=0
$all=@(Get-CimInstance -Namespace root\\wmi -ClassName MSPower_DeviceEnable -ErrorAction SilentlyContinue)
foreach($id in $ids){{
  foreach($p in $all){{ if($p.InstanceName -like ($id + '_*')){{ Set-CimInstance -InputObject $p -Property @{{Enable={val}}} -ErrorAction SilentlyContinue; $n++ }} }}
  $k='HKLM:\\SYSTEM\\CurrentControlSet\\Enum\\' + $id + '\\Device Parameters'
  if(Test-Path -LiteralPath $k){{
    New-ItemProperty -LiteralPath $k -Name EnhancedPowerManagementEnabled -Value {reg} -PropertyType DWord -Force -ErrorAction SilentlyContinue | Out-Null
    New-ItemProperty -LiteralPath $k -Name AllowIdleIrpInD3 -Value {reg} -PropertyType DWord -Force -ErrorAction SilentlyContinue | Out-Null
    New-ItemProperty -LiteralPath $k -Name SelectiveSuspendEnabled -Value ([byte[]]({reg})) -PropertyType Binary -Force -ErrorAction SilentlyContinue | Out-Null
    $r++
  }}
}}
"WMI=$n REG=$r"
"""
    rc, out = _ps(script)
    m = re.search(r"WMI=(\d+) REG=(\d+)", out)
    if not m:
        return False, out[:300]
    n, r = int(m.group(1)), int(m.group(2))
    if n == 0 and r == 0:
        return False, "設定できる項目が見つかりませんでした（管理者権限が必要です）"
    word = "許可" if allow else "無効化"
    return True, f"省電力による電源オフを{word}しました（電源管理 {n} 件・機器設定 {r} 件）。反映には機器の再起動が必要です"


def device_power_saving_state(instance_id: str) -> bool | None:
    """True=省電力で切られる可能性あり / False=無効化済み / None=不明 (管理者以外は不明になりやすい)."""
    rc, out = _ps(f"$p=Get-CimInstance -Namespace root\\wmi -ClassName MSPower_DeviceEnable -ErrorAction Stop | "
                  f"Where-Object {{ $_.InstanceName -like ({_psq(instance_id)} + '_*') }}; if($p){{ [string]$p[0].Enable }}")
    if "True" in out:
        return True
    if "False" in out:
        return False
    return None


# ---------------------------------------------------------------- 電源設定
SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
SET_SELECTIVE = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"


def selective_suspend_state() -> tuple[int | None, int | None]:
    """(AC, DC) 1=有効 0=無効 None=不明"""
    rc, out = run_cmd(["powercfg", "/query", "SCHEME_CURRENT", SUB_USB, SET_SELECTIVE])
    if rc != 0:
        return None, None
    vals = re.findall(r":\s*0x([0-9a-fA-F]{8})\s*$", out, re.M)
    if len(vals) >= 2:
        return int(vals[-2], 16), int(vals[-1], 16)
    return None, None


def set_selective_suspend(enabled: bool) -> tuple[bool, str]:
    v = "1" if enabled else "0"
    msgs = []
    ok = True
    for sw in ("/SETACVALUEINDEX", "/SETDCVALUEINDEX"):
        rc, out = run_cmd(["powercfg", sw, "SCHEME_CURRENT", SUB_USB, SET_SELECTIVE, v])
        ok &= rc == 0
        if out:
            msgs.append(out)
    rc, out = run_cmd(["powercfg", "/SETACTIVE", "SCHEME_CURRENT"])
    ok &= rc == 0
    return ok, "\n".join(msgs) or ("USB セレクティブサスペンドを" + ("有効" if enabled else "無効") + "にしました")
