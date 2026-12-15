"""USB ベンダー ID (VID) → メーカー名、および既知の製品の辞書.

内蔵辞書に加えて、usb.ids (linux-usb.org 配布の USB ID 一覧) が
%LOCALAPPDATA%\\USBDoctor\\usb.ids にあれば製品名まで引けるようにする。
"""
from __future__ import annotations

import os
import urllib.request

VENDORS: dict[str, str] = {
    "03EB": "Atmel (Microchip)", "03F0": "HP", "0403": "FTDI", "0409": "NEC", "040A": "Kodak",
    "0411": "BUFFALO (バッファロー)", "041E": "Creative", "0424": "Microchip (SMSC)", "043E": "LG Electronics",
    "0451": "Texas Instruments", "045E": "Microsoft", "0461": "Primax", "046A": "Cherry", "046D": "Logitech (ロジクール)",
    "0471": "Philips", "047D": "Kensington", "047F": "Poly (Plantronics)", "0480": "Toshiba (東芝)",
    "0483": "STMicroelectronics", "0489": "Foxconn", "048D": "ITE Tech", "0499": "Yamaha / Steinberg",
    "04A9": "Canon (キヤノン)", "04B4": "Cypress (Infineon)", "04B8": "Seiko Epson (エプソン)",
    "04BB": "I-O DATA (アイ・オー・データ)", "04CA": "Lite-On", "04D8": "Microchip", "04D9": "Holtek",
    "04DA": "Panasonic (パナソニック)", "04E8": "Samsung", "04F2": "Chicony", "04F3": "Elan", "04F9": "Brother (ブラザー)",
    "04FE": "PFU", "050D": "Belkin", "0529": "Thales (Sentinel / HASP)", "054C": "Sony (ソニー)", "056A": "Wacom (ワコム)",
    "056E": "ELECOM (エレコム)", "057E": "Nintendo (任天堂)", "0582": "Roland / BOSS (ローランド)",
    "058F": "Alcor Micro", "059F": "LaCie", "05AC": "Apple", "05C6": "Qualcomm", "05CA": "Ricoh (リコー)",
    "05DC": "Lexar", "05E3": "Genesys Logic", "0644": "TEAC / TASCAM", "064F": "WIBU-Systems (CodeMeter)",
    "067B": "Prolific", "06CB": "Synaptics", "0763": "M-Audio", "0781": "SanDisk", "0789": "Logitec (ロジテック)",
    "07CA": "AVerMedia", "07D1": "D-Link", "07FD": "MOTU", "0819": "Steinberg eLicenser", "088E": "PACE (iLok)",
    "08BB": "Texas Instruments (Burr-Brown)", "08E6": "Gemalto", "090C": "Silicon Motion", "0930": "Toshiba (東芝)",
    "093A": "PixArt", "0944": "KORG (コルグ)", "0951": "Kingston", "0955": "NVIDIA", "09DA": "A4Tech",
    "09E8": "AKAI Professional", "0A12": "Cambridge Silicon Radio (Qualcomm)", "0A5C": "Broadcom",
    "0A92": "ESI Audiotechnik", "0B05": "ASUS", "0B95": "ASIX", "0BB4": "HTC", "0BC2": "Seagate", "0BDA": "Realtek",
    "0C45": "Sonix (Microdia)", "0C76": "JMTek", "0CF3": "Qualcomm Atheros", "0D28": "Arm (DAPLink)",
    "0D8C": "C-Media", "0DB0": "MSI", "0E0F": "VMware", "0E8D": "MediaTek", "0F0D": "HORI", "0FCE": "Sony Mobile",
    "0FD9": "Elgato", "1004": "LG Electronics", "1022": "AMD", "1038": "SteelSeries", "1050": "Yubico",
    "1058": "Western Digital", "1083": "Canon Electronics (キヤノン電子)", "10C4": "Silicon Labs", "10D6": "Actions Semi",
    "10DE": "NVIDIA", "1209": "pid.codes (オープンハードウェア)", "1235": "Focusrite / Novation", "125F": "ADATA",
    "1366": "SEGGER", "1395": "Sennheiser / EPOS", "1397": "BEHRINGER", "13FE": "Phison", "1462": "MSI",
    "14CD": "Super Top", "1532": "Razer", "152A": "Thesycon (USB オーディオ用 IC/ドライバー)", "152D": "JMicron",
    "154B": "PNY", "1686": "ZOOM", "16C0": "Van Ooijen / Teensy (共有 VID)", "16D0": "MCS (共有 VID)",
    "174C": "ASMedia", "17CC": "Native Instruments", "17E9": "DisplayLink", "17EF": "Lenovo", "18A5": "Verbatim", "18D1": "Google",
    "1915": "Nordic Semiconductor", "1949": "Amazon", "194F": "PreSonus", "1A2C": "China Resource Semico",
    "1A40": "Terminus Technology", "1A86": "QinHeng (WCH)", "1B1C": "Corsair", "1BCF": "Sunplus Innovation",
    "1D50": "OpenMoko (オープンハードウェア)", "1D6B": "Linux Foundation", "1E7D": "ROCCAT", "1F75": "Innostor",
    "2001": "D-Link", "2040": "Hauppauge", "20A0": "Nitrokey / Clay Logic", "20B1": "XMOS", "2109": "VIA Labs",
    "2341": "Arduino", "2357": "TP-Link", "2467": "Nektar Technology", "24AE": "Rapoo", "256C": "HUION",
    "262A": "Savitech", "2672": "GoPro", "2708": "Audient", "2717": "Xiaomi", "28DE": "Valve", "28E9": "GigaDevice",
    "2972": "FiiO", "2A03": "Arduino", "2A39": "RME", "2B73": "Pioneer DJ / AlphaTheta", "2C7C": "Quectel",
    "2CA3": "DJI", "2DC8": "8BitDo", "2E8A": "Raspberry Pi", "303A": "Espressif", "30DE": "KIOXIA (キオクシア)",
    "3297": "ZSA", "3434": "Keychron", "8086": "Intel", "8087": "Intel", "8564": "Transcend",
}

# オーディオインターフェースを主に作っているメーカー (独自ドライバー機の判定用)
AUDIO_IF_VENDORS = {"2A39", "1235", "07FD", "194F", "2708", "0499", "1686", "1397", "0763", "0644", "0A92",
                    "17CC", "0582"}
DONGLE_VENDORS = {"088E": "iLok (プラグインのライセンスキー)", "0819": "USB-eLicenser (Steinberg ライセンスキー)",
                  "064F": "CodeMeter (ライセンスキー)", "0529": "Sentinel / HASP (ライセンスキー)"}
SECURITY_KEY_VENDORS = {"1050": "YubiKey (セキュリティキー)", "20A0": "Nitrokey (セキュリティキー)"}
SERIAL_VENDORS = {"0403", "067B", "10C4", "1A86"}
MCU_VENDORS = {"2341", "2A03", "2E8A", "303A", "03EB", "0483", "1209", "0D28", "1366"}
STORAGE_BRIDGE_VENDORS = {"174C", "152D", "0BDA", "1F75", "14CD", "2537"}

KNOWN_PRODUCTS: dict[str, tuple[str, str]] = {
    # "VID:PID": (カテゴリ, 説明)
    "054C:06C3": ("ICカード", "NFC / FeliCa リーダー (PaSoRi RC-S380)"),
    "054C:06C1": ("ICカード", "NFC / FeliCa リーダー (PaSoRi RC-S380)"),
    "054C:02E1": ("ICカード", "NFC / FeliCa リーダー (PaSoRi RC-S330)"),
    "054C:0DC8": ("ICカード", "NFC / FeliCa リーダー (PaSoRi RC-S300)"),
    "054C:0DC9": ("ICカード", "NFC / FeliCa リーダー (PaSoRi RC-S300)"),
    "0B05:19AF": ("LED/RGB", "ASUS AURA (マザーボードの LED 制御)"),
    "0B05:18F3": ("LED/RGB", "ASUS AURA (マザーボードの LED 制御)"),
    "0FD9:0080": ("入力機器", "Stream Deck (ショートカット ボタン)"),
    "0FD9:006D": ("入力機器", "Stream Deck (ショートカット ボタン)"),
    "0FD9:0060": ("入力機器", "Stream Deck (ショートカット ボタン)"),
    "0FD9:0063": ("入力機器", "Stream Deck Mini"),
    "0FD9:0084": ("入力機器", "Stream Deck + "),
}


# ---------------------------------------------------------------- usb.ids
USB_IDS_URL = "http://www.linux-usb.org/usb.ids"
_ids_vendors: dict[str, str] = {}
_ids_products: dict[str, str] = {}
_ids_loaded = False


def ids_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "USBDoctor", "usb.ids")


def _load_ids():
    global _ids_loaded
    _ids_loaded = True
    p = ids_path()
    if not os.path.exists(p):
        return
    vid = None
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            if line.startswith("C "):  # クラス定義以降は不要
                break
            if line[0] != "\t":
                vid = line[:4].upper()
                _ids_vendors[vid] = line[4:].strip()
            elif vid and line[1] != "\t":
                _ids_products[f"{vid}:{line[1:5].upper()}"] = line[5:].strip()


def ids_available() -> bool:
    return os.path.exists(ids_path())


def download_ids() -> tuple[bool, str]:
    p = ids_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        req = urllib.request.Request(USB_IDS_URL, headers={"User-Agent": "USBDoctor"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
    except Exception as e:  # noqa: BLE001
        return False, f"ダウンロードに失敗しました: {e}"
    if b"\n" not in data[:2000] or len(data) < 100_000:
        return False, "取得したデータが USB ID 一覧の形式ではありません"
    tmp = p + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, p)
    global _ids_loaded
    _ids_loaded = False
    _ids_vendors.clear()
    _ids_products.clear()
    return True, f"USB ID 一覧を更新しました ({len(data) // 1024} KB)"


def vendor_name(vid: str) -> str:
    vid = (vid or "").upper()
    if not vid or vid == "0000":
        return ""
    if vid in VENDORS:
        return VENDORS[vid]
    if not _ids_loaded:
        _load_ids()
    return _ids_vendors.get(vid, "")


def product_name(vid: str, pid: str) -> str:
    if not vid or not pid:
        return ""
    if not _ids_loaded:
        _load_ids()
    return _ids_products.get(f"{vid.upper()}:{pid.upper()}", "")
