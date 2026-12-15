"""ドライバー管理: 候補ドライバーの列挙・切り替え・バックアップ・INF 適用・Windows Update 検索.

デバイスマネージャーの「コンピューター上の利用可能なドライバーの一覧から選択」と同じ
SetupAPI (SetupDiBuildDriverInfoList → DiInstallDevice) を使い、1 台の機器だけに
指定したドライバーを入れる。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import subprocess
from dataclasses import dataclass

import usb_core as uc

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
newdev = ctypes.WinDLL("newdev", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
INVALID_HANDLE = ctypes.c_void_p(-1).value

SPDIT_CLASSDRIVER = 1
SPDIT_COMPATDRIVER = 2
DNF_INSTALLEDDRIVER = 0x00040000
DNF_INBOX_DRIVER = 0x00100000
DNF_BAD_DRIVER = 0x00000008
DNF_OLD_DRIVER = 0x00000002
DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x00000800
DI_FLAGSEX_INSTALLEDDRIVER = 0x04000000
INSTALLFLAG_FORCE = 0x00000001
ERROR_NO_MORE_ITEMS = 259


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", uc.GUID), ("DevInst", wt.DWORD), ("Reserved", ULONG_PTR)]


class SP_DRVINFO_DATA_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("DriverType", wt.DWORD), ("Reserved", ULONG_PTR),
                ("Description", wt.WCHAR * 256), ("MfgName", wt.WCHAR * 256), ("ProviderName", wt.WCHAR * 256),
                ("DriverDate", wt.FILETIME), ("DriverVersion", ctypes.c_ulonglong)]


class SP_DRVINFO_DETAIL_DATA_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InfDate", wt.FILETIME), ("CompatIDsOffset", wt.DWORD),
                ("CompatIDsLength", wt.DWORD), ("Reserved", ULONG_PTR), ("SectionName", wt.WCHAR * 256),
                ("InfFileName", wt.WCHAR * 260), ("DrvDescription", wt.WCHAR * 256), ("HardwareID", wt.WCHAR * 1)]


class SP_DRVINSTALL_PARAMS(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("Rank", wt.DWORD), ("Flags", wt.DWORD), ("PrivateData", ULONG_PTR),
                ("Reserved", wt.DWORD)]


class SP_DEVINSTALL_PARAMS_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("Flags", wt.DWORD), ("FlagsEx", wt.DWORD), ("hwndParent", wt.HWND),
                ("InstallMsgHandler", ctypes.c_void_p), ("InstallMsgHandlerContext", ctypes.c_void_p),
                ("FileQueue", ctypes.c_void_p), ("ClassInstallReserved", ULONG_PTR), ("Reserved", wt.DWORD),
                ("DriverPath", wt.WCHAR * 260)]


setupapi.SetupDiCreateDeviceInfoList.argtypes = [ctypes.c_void_p, wt.HWND]
setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
setupapi.SetupDiOpenDeviceInfoW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
setupapi.SetupDiBuildDriverInfoList.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD]
setupapi.SetupDiEnumDriverInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.DWORD, wt.DWORD,
                                            ctypes.POINTER(SP_DRVINFO_DATA_W)]
setupapi.SetupDiGetDriverInfoDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                 ctypes.POINTER(SP_DRVINFO_DATA_W), ctypes.c_void_p, wt.DWORD,
                                                 ctypes.POINTER(wt.DWORD)]
setupapi.SetupDiGetDriverInstallParamsW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                    ctypes.POINTER(SP_DRVINFO_DATA_W), ctypes.POINTER(SP_DRVINSTALL_PARAMS)]
setupapi.SetupDiGetDeviceInstallParamsW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                    ctypes.POINTER(SP_DEVINSTALL_PARAMS_W)]
setupapi.SetupDiSetDeviceInstallParamsW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                                    ctypes.POINTER(SP_DEVINSTALL_PARAMS_W)]
setupapi.SetupDiSetSelectedDriverW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                               ctypes.POINTER(SP_DRVINFO_DATA_W)]
newdev.DiInstallDevice.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                   ctypes.POINTER(SP_DRVINFO_DATA_W), wt.DWORD, ctypes.POINTER(wt.BOOL)]
newdev.UpdateDriverForPlugAndPlayDevicesW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.POINTER(wt.BOOL)]


@dataclass
class DriverCandidate:
    index: int
    list_type: int
    description: str
    manufacturer: str
    provider: str
    version: str
    date: str
    inf_path: str
    section: str
    hardware_id: str
    rank: int
    flags: int
    installed: bool = False
    best: bool = False

    @property
    def version_tuple(self) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in self.version.split("."))
        except ValueError:
            return (0,)

    @property
    def inf_name(self) -> str:
        return os.path.basename(self.inf_path)

    @property
    def inbox(self) -> bool:
        return bool(self.flags & DNF_INBOX_DRIVER) or not self.inf_name.lower().startswith("oem")

    @property
    def kind(self) -> str:
        return "Windows 標準" if self.inbox else "追加ドライバー"

    @property
    def match_label(self) -> str:
        if self.list_type == SPDIT_CLASSDRIVER and not (self.rank & 0xFFFF) < 0x4000:
            return "非対応 (強制)"
        r = self.rank & 0xFFFF
        if r < 0x1000:
            return "専用 (製品 ID 一致)"
        if r < 0x3000:
            return "部分一致"
        return "汎用 (機器の種類で一致)"


def _neg(date: str) -> str:
    """日付文字列の降順ソート用キー."""
    return "".join(chr(0x7F - ord(ch)) for ch in (date or "0000-00-00"))


def _ver(v: int) -> str:
    return f"{(v >> 48) & 0xFFFF}.{(v >> 32) & 0xFFFF}.{(v >> 16) & 0xFFFF}.{v & 0xFFFF}"


def _ft_date(ft: wt.FILETIME) -> str:
    v = (ft.dwHighDateTime << 32) | ft.dwLowDateTime
    if not v:
        return ""
    try:
        return (dt.datetime(1601, 1, 1) + dt.timedelta(microseconds=v // 10)).strftime("%Y-%m-%d")
    except OverflowError:
        return ""


class DevInfo:
    """1 台の機器の SetupAPI ハンドル (with 文で使う)."""

    def __init__(self, instance_id: str):
        self.hdi = setupapi.SetupDiCreateDeviceInfoList(None, None)
        if not self.hdi or self.hdi == INVALID_HANDLE:
            raise OSError("SetupDiCreateDeviceInfoList に失敗")
        self.dev = SP_DEVINFO_DATA()
        self.dev.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
        if not setupapi.SetupDiOpenDeviceInfoW(self.hdi, instance_id, None, 0, ctypes.byref(self.dev)):
            err = ctypes.get_last_error()
            self.close()
            raise OSError(f"機器を開けません (エラー {err})")
        self.drivers: list[tuple[DriverCandidate, SP_DRVINFO_DATA_W]] = []

    def close(self):
        if self.hdi:
            setupapi.SetupDiDestroyDeviceInfoList(self.hdi)
            self.hdi = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def build(self, include_class: bool = False) -> list[DriverCandidate]:
        types = [SPDIT_COMPATDRIVER] + ([SPDIT_CLASSDRIVER] if include_class else [])
        p = SP_DEVINSTALL_PARAMS_W()
        p.cbSize = ctypes.sizeof(SP_DEVINSTALL_PARAMS_W)
        if setupapi.SetupDiGetDeviceInstallParamsW(self.hdi, ctypes.byref(self.dev), ctypes.byref(p)):
            p.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS
            setupapi.SetupDiSetDeviceInstallParamsW(self.hdi, ctypes.byref(self.dev), ctypes.byref(p))
        seen = set()
        out: list[DriverCandidate] = []
        for t in types:
            if not setupapi.SetupDiBuildDriverInfoList(self.hdi, ctypes.byref(self.dev), t):
                continue
            i = 0
            while True:
                dd = SP_DRVINFO_DATA_W()
                dd.cbSize = ctypes.sizeof(SP_DRVINFO_DATA_W)
                if not setupapi.SetupDiEnumDriverInfoW(self.hdi, ctypes.byref(self.dev), t, i, ctypes.byref(dd)):
                    break
                cand = self._detail(dd, t, i)
                i += 1
                if cand is None:
                    continue
                key = (cand.inf_path.lower(), cand.section.lower(), cand.description, cand.version)
                if key in seen:
                    continue
                seen.add(key)
                out.append(cand)
                self.drivers.append((cand, dd))
        comp = [c for c in out if c.list_type == SPDIT_COMPATDRIVER and not (c.flags & DNF_BAD_DRIVER)]
        if comp:
            # Windows と同じ選び方: 一致度 → 日付の新しさ → バージョンの新しさ
            min(comp, key=lambda c: (c.rank, _neg(c.date), tuple(-x for x in c.version_tuple))).best = True
        return out

    def _detail(self, dd: SP_DRVINFO_DATA_W, t: int, i: int) -> DriverCandidate | None:
        size = 16384
        buf = ctypes.create_string_buffer(size)
        det = ctypes.cast(buf, ctypes.POINTER(SP_DRVINFO_DETAIL_DATA_W)).contents
        det.cbSize = ctypes.sizeof(SP_DRVINFO_DETAIL_DATA_W)
        req = wt.DWORD()
        if not setupapi.SetupDiGetDriverInfoDetailW(self.hdi, ctypes.byref(self.dev), ctypes.byref(dd), buf, size,
                                                    ctypes.byref(req)):
            return None
        hwid = ctypes.wstring_at(ctypes.addressof(det) + SP_DRVINFO_DETAIL_DATA_W.HardwareID.offset)
        ip = SP_DRVINSTALL_PARAMS()
        ip.cbSize = ctypes.sizeof(SP_DRVINSTALL_PARAMS)
        rank, flags = 0xFFFFFFFF, 0
        if setupapi.SetupDiGetDriverInstallParamsW(self.hdi, ctypes.byref(self.dev), ctypes.byref(dd), ctypes.byref(ip)):
            rank, flags = ip.Rank, ip.Flags
        return DriverCandidate(
            index=i, list_type=t, description=dd.Description, manufacturer=dd.MfgName, provider=dd.ProviderName,
            version=_ver(dd.DriverVersion), date=_ft_date(dd.DriverDate), inf_path=det.InfFileName,
            section=det.SectionName, hardware_id=hwid, rank=rank, flags=flags,
            installed=bool(flags & DNF_INSTALLEDDRIVER))

    def install(self, cand: DriverCandidate) -> tuple[bool, str]:
        for c, dd in self.drivers:
            if c is cand:
                if not setupapi.SetupDiSetSelectedDriverW(self.hdi, ctypes.byref(self.dev), ctypes.byref(dd)):
                    return False, f"ドライバーを選択できません (エラー {ctypes.get_last_error()})"
                reboot = wt.BOOL(False)
                ok = newdev.DiInstallDevice(None, self.hdi, ctypes.byref(self.dev), ctypes.byref(dd), 0,
                                            ctypes.byref(reboot))
                if not ok:
                    err = ctypes.get_last_error()
                    return False, f"インストールに失敗しました (エラー {err}: {_winerr(err)})"
                return True, "ドライバーを切り替えました" + ("（再起動が必要です）" if reboot.value else "")
        return False, "候補が見つかりません"


def _winerr(code: int) -> str:
    msgs = {5: "管理者権限が必要です", 2: "ファイルが見つかりません", 0xE0000203: "このドライバーは対象外です",
            0xE000020B: "機器が見つかりません", 0xE0000247: "ドライバー署名がありません",
            0x800B0100: "ドライバーに署名がありません", 1223: "キャンセルされました"}
    code &= 0xFFFFFFFF
    if code in msgs:
        return msgs[code]
    try:
        return ctypes.FormatError(code).strip()
    except Exception:  # noqa: BLE001
        return hex(code)


_NOT_FOR_DEVICES = ("pci\\", "acpi\\", "usb4\\", "usbfn\\", "root\\", "urs\\", "ucm", "sd\\")
_HUB_IDS = ("usb\\root_hub", "usb\\usb20_hub", "usb\\usb30_hub")


def list_drivers(instance_id: str, include_class: bool = False, is_hub: bool = False) -> list[DriverCandidate]:
    with DevInfo(instance_id) as di:
        out = di.build(include_class)
    res = []
    for c in out:
        if c.list_type == SPDIT_CLASSDRIVER and not c.installed:
            h = c.hardware_id.lower()
            if h.startswith(_NOT_FOR_DEVICES):
                continue  # コントローラー等の機器用ではないドライバー
            if h.startswith(_HUB_IDS) != is_hub:
                continue
        res.append(c)
    order = {True: 0, False: 1}
    res.sort(key=lambda c: (order[c.installed], order[c.best], c.list_type, c.rank & 0xFFFF, c.description))
    return res


def install_driver(instance_id: str, cand: DriverCandidate, include_class: bool = False) -> tuple[bool, str]:
    """候補を作り直してから同じものを探して入れる (ハンドルを跨がないため)."""
    with DevInfo(instance_id) as di:
        cands = di.build(include_class or cand.list_type == SPDIT_CLASSDRIVER)
        for c in cands:
            if (c.inf_path.lower(), c.section.lower(), c.description, c.version) == \
                    (cand.inf_path.lower(), cand.section.lower(), cand.description, cand.version):
                return di.install(c)
    return False, "選んだドライバーが見つかりませんでした（一覧を更新してください）"


def install_inf_for_device(hardware_id: str, inf_path: str) -> tuple[bool, str]:
    """INF を指定してその機器 (同じハードウェア ID の機器) に強制適用する。"""
    reboot = wt.BOOL(False)
    ok = newdev.UpdateDriverForPlugAndPlayDevicesW(None, hardware_id, os.path.abspath(inf_path),
                                                   INSTALLFLAG_FORCE, ctypes.byref(reboot))
    if not ok:
        err = ctypes.get_last_error()
        return False, f"適用に失敗しました (エラー 0x{err & 0xFFFFFFFF:08X}: {_winerr(err)})"
    return True, "ドライバーを適用しました" + ("（再起動が必要です）" if reboot.value else "")


def add_driver_folder(path: str) -> tuple[bool, str]:
    """フォルダー/INF をドライバーストアに追加し、一致する機器に入れる。"""
    if os.path.isdir(path):
        rc, out = uc.pnputil("/add-driver", os.path.join(path, "*.inf"), "/subdirs", "/install", timeout=600)
    else:
        rc, out = uc.pnputil("/add-driver", path, "/install", timeout=600)
    # 3010 = 再起動が必要
    return rc in (0, 3010), out


def backup_dir() -> str:
    base = os.path.join(os.path.expanduser("~"), "Documents", "USBDoctor", "DriverBackup")
    os.makedirs(base, exist_ok=True)
    return base


def backup_driver(inf_name: str, label: str = "") -> tuple[bool, str]:
    """oemXX.inf をドライバーストアからフォルダーへ書き出す (Windows 標準ドライバーは不要)."""
    if not inf_name.lower().startswith("oem"):
        return True, f"{inf_name} は Windows 標準ドライバーのためバックアップ不要です"
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in label)[:40].strip() or "driver"
    dest = os.path.join(backup_dir(), f"{dt.datetime.now():%Y%m%d_%H%M%S}_{safe}_{inf_name.split('.')[0]}")
    os.makedirs(dest, exist_ok=True)
    rc, out = uc.pnputil("/export-driver", inf_name, dest)
    if rc == 0:
        return True, f"バックアップしました: {dest}"
    return False, out


def delete_driver_package(inf_name: str, force: bool = False) -> tuple[bool, str]:
    if not inf_name.lower().startswith("oem"):
        return False, "Windows 標準ドライバーは削除できません"
    args = ["/delete-driver", inf_name, "/uninstall"]
    if force:
        args.append("/force")
    rc, out = uc.pnputil(*args)
    return rc in (0, 3010), out


# ---------------------------------------------------------------- PowerShell 呼び出し
def run_ps(script: str, timeout: int = 900) -> tuple[int, str]:
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8\n$ProgressPreference='SilentlyContinue'\n" + script
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", enc], capture_output=True, timeout=timeout,
                           creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return -1, "タイムアウトしました"
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace") if p.stderr else ""
    return p.returncode, (out + ("\n" + err if err.strip() else "")).strip()


def create_restore_point(desc: str = "USB Doctor ドライバー変更前") -> tuple[bool, str]:
    rc, out = run_ps(f"Checkpoint-Computer -Description '{desc}' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop;"
                     " 'OK'", timeout=300)
    if rc == 0 and "OK" in out:
        return True, "復元ポイントを作成しました"
    if "1440" in out or "24" in out and "時間" in out:
        return True, "直近 24 時間以内に復元ポイントがあるため新規作成は省略されました"
    return False, "復元ポイントを作成できませんでした（システムの保護が無効の可能性）: " + out[:200]


# ---------------------------------------------------------------- Windows Update
WU_SEARCH = r"""
$ErrorActionPreference='Stop'
$s=New-Object -ComObject Microsoft.Update.Session
$s.ClientApplicationID='USB Doctor'
$q=$s.CreateUpdateSearcher()
$r=$q.Search("IsInstalled=0 and Type='Driver'")
$out=@()
foreach($u in $r.Updates){
  $out += [pscustomobject]@{
    Title=$u.Title; HardwareID=$u.DriverHardwareID; Provider=$u.DriverProvider; Model=$u.DriverModel;
    Class=$u.DriverClass; Date=$(try{$u.DriverVerDate.ToString('yyyy-MM-dd')}catch{''});
    SizeMB=[math]::Round($u.MaxDownloadSize/1MB,1); UpdateID=$u.Identity.UpdateID }
}
ConvertTo-Json -InputObject @($out) -Compress -Depth 3
"""

WU_INSTALL = r"""
$ErrorActionPreference='Stop'
$s=New-Object -ComObject Microsoft.Update.Session
$s.ClientApplicationID='USB Doctor'
$q=$s.CreateUpdateSearcher()
$r=$q.Search("UpdateID='__ID__'")
if($r.Updates.Count -eq 0){ 'NOTFOUND'; exit 2 }
$c=New-Object -ComObject Microsoft.Update.UpdateColl
foreach($u in $r.Updates){ if(-not $u.EulaAccepted){ $u.AcceptEula() }; [void]$c.Add($u) }
$d=$s.CreateUpdateDownloader(); $d.Updates=$c; $dr=$d.Download()
$i=$s.CreateUpdateInstaller(); $i.Updates=$c; $ir=$i.Install()
"RESULT=$($ir.ResultCode) REBOOT=$($ir.RebootRequired)"
"""


def wu_search() -> tuple[bool, list[dict] | str]:
    rc, out = run_ps(WU_SEARCH, timeout=900)
    data = uc.json_line(out)
    if data is None:
        return False, out[:400] or "Windows Update の検索に失敗しました"
    if isinstance(data, dict):
        data = [data]
    return True, data


def wu_match(updates: list[dict], ids: list[str]) -> list[dict]:
    want = {i.upper() for i in ids}
    return [u for u in updates if (u.get("HardwareID") or "").upper() in want]


def wu_install(update_id: str) -> tuple[bool, str]:
    if not all(ch.isalnum() or ch == "-" for ch in update_id):
        return False, "不正な更新 ID"
    rc, out = run_ps(WU_INSTALL.replace("__ID__", update_id), timeout=1800)
    if "RESULT=2" in out or "RESULT=3" in out:
        return True, "Windows Update からドライバーをインストールしました" + \
            ("（再起動が必要です）" if "REBOOT=True" in out else "")
    return False, out[:400]


def device_ids(instance_id: str) -> list[str]:
    """ハードウェア ID + 互換 ID."""
    dn = uc._locate(instance_id)
    if dn is None:
        return []
    out = []
    for k in ("HardwareIds", "CompatibleIds"):
        v = uc._get_prop(dn, uc.KEYS[k])
        if isinstance(v, list):
            out += v
    return out
