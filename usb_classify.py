"""機器のカテゴリ判定 (ストレージ / ドングル / ハブ / オーディオ IF など).

判定材料 (信頼度の高い順):
  1. 機器自身のディスクリプタ (インターフェース構成・エンドポイント・チャンネル数)
  2. Windows の互換 ID (USB\\Class_xx&SubClass_yy&Prot_zz) ※未接続・エラー機器でも残っている
  3. 配下に作られたデバイス (ディスク・オーディオ端子・MIDI 端子など) の種類
  4. VID のメーカー、製品名のキーワード
"""
from __future__ import annotations

import re

import usb_core as uc
import usb_vendors as uv

ICONS = {
    "コントローラー": "🖥", "ハブ": "🔀", "ストレージ": "💾", "オーディオIF": "🎚", "USB DAC": "🎧",
    "マイク/録音": "🎙", "オーディオ": "🔊", "MIDI": "🎹", "キーボード": "⌨", "マウス": "🖱",
    "入力機器": "🎛", "ゲームパッド": "🎮", "ドングル": "🔑", "セキュリティキー": "🔐", "Bluetooth": "📶",
    "ネットワーク": "🌐", "カメラ/キャプチャ": "📷", "シリアル変換": "🔌", "マイコン": "🔧", "ICカード": "💳",
    "プリンター": "🖨", "スキャナー": "🖨", "スマホ/携帯機器": "📱", "LED/RGB": "💡", "ファーム更新": "⚙",
    "USB-C 通知": "⚠", "ベンダー独自": "🔲", "認識失敗": "⚠", "サブ機能": "·", "不明": "❔",
}

_CLS_RE = re.compile(r"USB\\Class_([0-9A-F]{2})&SubClass_([0-9A-F]{2})&Prot_([0-9A-F]{2})", re.I)

# Windows のデバイス クラス → (カテゴリ, 説明)  ※サブデバイス用
WIN_CLASS = {
    "diskdrive": ("ストレージ", "ディスク本体"), "cdrom": ("ストレージ", "光学ドライブ"),
    "volume": ("ストレージ", "ボリューム"), "scsiadapter": ("ストレージ", "UAS ストレージ コントローラー"),
    "keyboard": ("キーボード", "キーボード機能"), "mouse": ("マウス", "マウス機能"),
    "hidclass": ("入力機器", "HID 機能"), "audioendpoint": ("オーディオ", "オーディオ端子"),
    "media": ("オーディオ", "オーディオ / MIDI ドライバー"), "midiendpoint": ("MIDI", "MIDI 端子"),
    "camera": ("カメラ/キャプチャ", "カメラ機能"), "image": ("スキャナー", "イメージング機器"),
    "net": ("ネットワーク", "ネットワーク アダプター"), "ports": ("シリアル変換", "COM ポート"),
    "bluetooth": ("Bluetooth", "Bluetooth"), "wpd": ("スマホ/携帯機器", "ポータブル デバイス"),
    "printer": ("プリンター", "プリンター"), "smartcardreader": ("ICカード", "スマートカード リーダー"),
    "biometric": ("入力機器", "指紋認証"), "dongles": ("ドングル", "ライセンス ドングル"),
    "softwaredevice": ("サブ機能", "ソフトウェア デバイス"), "usbdevice": ("ベンダー独自", "USB デバイス"),
}


def _kw(s: str, *words: str) -> bool:
    s = (s or "").lower()
    return any(w.lower() in s for w in words)


def _ifaces_from_compat(ids: list[str]) -> list[tuple[int, int, int]]:
    out = []
    for i in ids:
        m = _CLS_RE.search(i)
        if m:
            out.append(tuple(int(x, 16) for x in m.groups()))
            break  # 最も詳しい 1 件で十分
    return out


def classify_all(devs: dict[str, uc.UsbDevice]) -> None:
    kids: dict[str, list[str]] = {}
    for k, d in devs.items():
        if d.parent:
            kids.setdefault(d.parent.upper(), []).append(k)

    def descendants(k: str, depth: int = 0):
        if depth > 4:
            return
        for c in kids.get(k, []):
            yield devs[c]
            yield from descendants(c, depth + 1)

    for k, d in devs.items():
        d.vendor_name = uv.vendor_name(d.vid)
        d.product_name = uv.product_name(d.vid, d.pid)
        try:
            d.category, d.category_detail = _classify(d, k, list(descendants(k)), devs)
        except Exception as e:  # noqa: BLE001
            d.category, d.category_detail = "不明", f"判定エラー: {e}"


def _classify(d: uc.UsbDevice, k: str, desc: list[uc.UsbDevice], devs) -> tuple[str, str]:
    name = " ".join(x for x in (d.name, d.desc, d.bus_desc, d.product_name,
                                getattr(d.usb, "product", "") if d.usb else "") if x)
    vid, pid = d.vid, d.pid
    vp = f"{vid}:{pid}"
    wcls = (d.cls or "").lower()

    if d.is_controller:
        if _kw(name, "USB4"):
            return "コントローラー", "USB4 ホスト ルーター (Thunderbolt 互換)"
        if _kw(name, "Type-C", "UCSI", "Port Policy"):
            return "コントローラー", "USB Type-C ポート制御"
        if _kw(name, "eXtensible", "xHCI", "3.0", "3.1", "3.2"):
            return "コントローラー", "USB ホスト コントローラー (xHCI / USB 3.x)"
        return "コントローラー", "USB ホスト コントローラー"

    # USB 本体ではないサブデバイス
    if not k.startswith("USB\\"):
        if "MMDEVAPI" in k:
            direction = "出力 (再生)" if "{0.0.0." in k else "入力 (録音)" if "{0.0.1." in k else ""
            return "オーディオ", f"オーディオ端子 {direction}".strip()
        if k.startswith("HID\\"):
            return _hid_sub(d)
        cat, det = WIN_CLASS.get(wcls, ("サブ機能", d.cls or "サブデバイス"))
        return cat, det
    if "&MI_" in k:
        ifs = _ifaces_from_compat(d.compat_ids)
        num = int(re.search(r"&MI_([0-9A-F]{2})", k, re.I).group(1), 16)
        label = uv_iface_label(ifs, d)
        return "サブ機能", f"インターフェース #{num}: {label}"

    if vid == "0000":
        return "認識失敗", "機器が正しく応答していないため種類を判別できません"

    if d.is_hub or "ROOT_HUB" in k.upper():
        return _hub(d, k)

    # インターフェース構成
    usb = d.usb
    ifaces: list[tuple[int, int, int]] = []
    ch_in = ch_out = 0
    if usb and usb.interfaces:
        for i in usb.unique_ifaces:
            ifaces.append((i.cls, i.sub, i.proto))
            ch_in = max(ch_in, i.channels_in)
            ch_out = max(ch_out, i.channels_out)
        if usb.dev_class not in (0x00, 0xEF, 0xFF):
            ifaces.append((usb.dev_class, usb.dev_sub, usb.dev_proto))
    else:
        ifaces += _ifaces_from_compat(d.compat_ids)
        for c in devs.values():
            if c.parent.upper() == k and "&MI_" in c.instance_id.upper():
                ifaces += _ifaces_from_compat(c.compat_ids)
    classes = {c for c, _, _ in ifaces}

    sub_cls = {(x.cls or "").lower() for x in desc}
    render = any("MMDEVAPI" in x.instance_id.upper() and "{0.0.0." in x.instance_id for x in desc)
    capture = any("MMDEVAPI" in x.instance_id.upper() and "{0.0.1." in x.instance_id for x in desc)
    has_midi = any(c == 1 and s == 3 for c, s, _ in ifaces) or "midiendpoint" in sub_cls
    has_audio_stream = any(c == 1 and s == 2 for c, s, _ in ifaces)
    uac = ""
    for c, s, p in ifaces:
        if c == 1 and s in (1, 2):
            uac = {0x20: "UAC2.0", 0x30: "UAC3.0"}.get(p, "UAC1.0")
    if usb:
        for i in usb.unique_ifaces:
            if i.cls == 1 and i.sub == 2:
                if i.ep_in:
                    capture = True
                if i.ep_out:
                    render = True

    if vp in uv.KNOWN_PRODUCTS:
        return uv.KNOWN_PRODUCTS[vp]
    if vid in uv.DONGLE_VENDORS or wcls == "dongles":
        return "ドングル", uv.DONGLE_VENDORS.get(vid, "ライセンス ドングル")
    if vid in uv.SECURITY_KEY_VENDORS:
        return "セキュリティキー", uv.SECURITY_KEY_VENDORS[vid]

    if 0x0E in classes or "camera" in sub_cls:
        if _kw(name, "Cam Link", "Capture", "HDMI", "キャプチャ", "Game Capture") or vid in ("07CA", "2040"):
            return "カメラ/キャプチャ", "映像キャプチャ (HDMI 等の映像を取り込む)" + ("・音声付き" if capture else "")
        return "カメラ/キャプチャ", "Web カメラ" + ("・マイク付き" if capture else "")

    if 0x08 in classes or "diskdrive" in sub_cls or "cdrom" in sub_cls or "scsiadapter" in sub_cls \
            or (d.service or "").upper() in ("USBSTOR", "UASPSTOR"):
        return "ストレージ", _storage_detail(d, name, ifaces, desc)

    if 0x01 in classes or render or capture or has_midi or (wcls == "media"):
        return _audio(d, name, has_midi, has_audio_stream or render or capture, render, capture,
                      ch_in, ch_out, uac)

    if 0xE0 in classes or wcls == "bluetooth":
        return "Bluetooth", "Bluetooth アダプター" + (" (PC 内蔵)" if usb and usb.port_user_connectable is False else "")

    if wcls == "net" or any((c == 2 and s in (6, 0x0D, 0x0E)) or (c == 0xE0 and p == 3) or
                            (c == 0xEF and s == 4) for c, s, p in ifaces) or "net" in sub_cls:
        if _kw(name, "Wi-Fi", "WiFi", "Wireless", "802.11", "WLAN", "無線"):
            return "ネットワーク", "Wi-Fi アダプター"
        return "ネットワーク", "有線 LAN アダプター / テザリング"

    if vid in uv.MCU_VENDORS or (vid == "16C0" and "0478" <= pid <= "048F"):
        return "マイコン", "マイコン / 開発ボード" + (" (Teensy)" if vid == "16C0" else "")

    if wcls == "ports" or "ports" in sub_cls or any(c == 2 and s == 2 for c, s, _ in ifaces) \
            or vid in uv.SERIAL_VENDORS:
        return "シリアル変換", "USB シリアル変換 (COM ポート)"

    if 0x0B in classes or wcls == "smartcardreader":
        return "ICカード", "IC カードリーダー (マイナンバーカード等)"
    if 0x07 in classes or wcls == "printer":
        return "プリンター", "プリンター"
    if 0x06 in classes or wcls == "wpd" or "wpd" in sub_cls:
        if vid == "05AC":
            return "スマホ/携帯機器", "iPhone / iPad"
        return "スマホ/携帯機器", "スマートフォン / デジタルカメラ (PTP/MTP)"
    if vid == "05AC" and _kw(name, "Mobile", "iPhone", "iPad"):
        return "スマホ/携帯機器", "iPhone / iPad"
    if wcls == "image":
        return "スキャナー", "スキャナー / イメージング機器"
    if 0x11 in classes and len(classes) == 1:
        return "USB-C 通知", "Billboard (USB-C の映像出力等の代替モードが使えていない可能性)"
    if classes == {0xFE} or (classes and all(c == 0xFE for c in classes)):
        return "ファーム更新", "ファームウェア更新モード (DFU)"

    if _kw(name, "LED", "RGB", "AURA", "Mystic Light", "iCUE", "Polychrome"):
        return "LED/RGB", "LED / RGB ライティング制御"

    if any(c == 0xFF and s in (0x5D, 0x47) for c, s, _ in ifaces) or _kw(name, "Controller", "Gamepad", "Joystick", "Xbox"):
        if not _kw(name, "Host Controller"):
            return "ゲームパッド", "ゲーム コントローラー"

    if 0x03 in classes or wcls in ("hidclass", "keyboard", "mouse"):
        return _hid(d, name, ifaces, sub_cls)

    if classes and all(c == 0xFF for c in classes) or wcls == "usbdevice":
        drv = (d.service or "").lower()
        extra = " (WinUSB 汎用ドライバー)" if drv == "winusb" else f" (ドライバー: {d.service})" if d.service else ""
        return "ベンダー独自", "メーカー独自仕様の機器" + extra
    if wcls in WIN_CLASS:
        return WIN_CLASS[wcls]
    return "不明", "種類を特定できませんでした"


def uv_iface_label(ifs, d: uc.UsbDevice) -> str:
    import usb_info
    if ifs:
        return usb_info.iface_name(*ifs[0])
    return WIN_CLASS.get((d.cls or "").lower(), ("", d.cls or "不明"))[1]


def _hub(d: uc.UsbDevice, k: str) -> tuple[str, str]:
    if "ROOT_HUB" in k.upper():
        return "ハブ", "ルート ハブ (PC 本体のポート群)" + (f" ・ {d.hub_ports} ポート" if d.hub_ports else "")
    parts = []
    usb = d.usb
    if d.hub_usb3 or (usb and usb.dev_proto == 3) or "SuperSpeed" in (d.desc or ""):
        parts.append("USB 3.x ハブ")
    else:
        parts.append("USB 2.0 ハブ")
    if d.hub_ports:
        parts.append(f"{d.hub_ports} ポート")
    if usb and usb.self_powered is not None:
        parts.append("セルフパワー (電源付き/本体給電)" if usb.self_powered else "バスパワー (電源なし)")
    if usb and usb.port_user_connectable is False:
        parts.append("PC/モニター内蔵")
    if (d.desc or "").find("SuperSpeed") < 0 and usb and usb.ss_capable and usb.dev_proto != 3:
        parts.append("USB 3.x ハブの USB 2.0 側")
    return "ハブ", " ・ ".join(parts)


def _storage_detail(d, name, ifaces, desc) -> str:
    uas = any(c == 8 and p == 0x62 for c, _, p in ifaces) or (d.service or "").upper() == "UASPSTOR" \
        or any((x.cls or "").lower() == "scsiadapter" for x in desc)
    disks = [x for x in desc if (x.cls or "").lower() == "diskdrive"]
    allname = name + " " + " ".join(x.name or x.desc for x in disks)
    if _kw(allname, "Card", "Reader", "SD/MMC", "SDXC", "Multi-Card", "カード"):
        kind = "カードリーダー"
    elif _kw(allname, "CD", "DVD", "BD-", "Blu-ray", "光学") or any((x.cls or "").lower() == "cdrom" for x in desc):
        kind = "外付け光学ドライブ"
    elif _kw(allname, "Flash", "UFD", "TransMemory", "DataTraveler", "Cruzer", "JumpDrive", "Thumb", "Stick",
             "USB Disk", "メモリ"):
        kind = "USB メモリ"
    elif _kw(allname, "SSD", "NVMe"):
        kind = "外付け SSD"
    elif d.vid in uv.STORAGE_BRIDGE_VENDORS:
        kind = "外付けディスク (SATA/NVMe 変換ケース・HDD/SSD)"
    elif _kw(allname, "HDD", "HD-", "Portable", "External", "Desk", "Disk"):
        kind = "外付け HDD / SSD"
    else:
        kind = "ストレージ"
    tail = " ・ UAS (高速モード)" if uas else ""
    if len(disks) > 1:
        tail += f" ・ ディスク {len(disks)} 台"
    return kind + tail


def _audio(d, name, has_midi, has_audio, render, capture, ch_in, ch_out, uac) -> tuple[str, str]:
    def chs():
        s = []
        if ch_in:
            s.append(f"入力 {ch_in}ch")
        if ch_out:
            s.append(f"出力 {ch_out}ch")
        if uac:
            s.append(uac)
        return (" ・ " + " / ".join(s)) if s else ""

    vendor_audio = d.vid in uv.AUDIO_IF_VENDORS
    midi_kb = _kw(name, "Keyboard", "Keystation", "鍵盤", "Impact", "Launchkey", "piano", "Oxygen", "MicroKey")
    if midi_kb and not (render and capture):
        return "MIDI", "MIDI キーボード"
    if has_midi and not has_audio:
        if midi_kb:
            return "MIDI", "MIDI キーボード"
        if _kw(name, "Pad", "Control", "Launchpad", "MPD", "nano"):
            return "MIDI", "MIDI コントローラー"
        return "MIDI", "MIDI 機器 / MIDI インターフェース"
    if render and capture:
        det = "オーディオインターフェース (入出力)"
        if has_midi:
            det += " ・ MIDI 端子付き"
        if (d.cls or "").lower() == "media" and not uac:
            det += " ・ 専用ドライバー"
        return "オーディオIF", det + chs()
    if render and not capture:
        if _kw(name, "Speaker", "スピーカー"):
            return "オーディオ", "USB スピーカー" + chs()
        if _kw(name, "Headset", "Headphone", "ヘッドセット"):
            return "オーディオ", "USB ヘッドホン / ヘッドセット" + chs()
        return "USB DAC", "USB DAC / ヘッドホンアンプ (再生専用)" + chs()
    if capture and not render:
        return "マイク/録音", "USB マイク / 録音機器 (入力専用)" + chs()
    if vendor_audio or has_audio:
        det = "オーディオ / MIDI 機器 (専用ドライバー)" if vendor_audio else "オーディオ機器"
        if has_midi:
            det += " ・ MIDI 端子付き"
        return "オーディオ", det + chs()
    return "オーディオ", "オーディオ / MIDI 機器" + chs()


def _hid(d, name, ifaces, sub_cls) -> tuple[str, str]:
    kb = any(c == 3 and p == 1 for c, _, p in ifaces) or "keyboard" in sub_cls
    ms = any(c == 3 and p == 2 for c, _, p in ifaces) or "mouse" in sub_cls
    if _kw(name, "Trackball", "トラックボール"):
        return "マウス", "トラックボール"
    if _kw(name, "Tablet", "Pen", "ペン", "タブレット") or d.vid in ("056A", "256C"):
        return "入力機器", "ペンタブレット"
    if ms and not _kw(name, "Keyboard"):
        return "マウス", "マウス" + (" (キー割り当て機能付き)" if kb else "")
    if kb:
        return "キーボード", "キーボード"
    if _kw(name, "UPS"):
        return "入力機器", "UPS (無停電電源装置) の監視"
    return "入力機器", "HID 機器 (ボタン・コントローラー・制御用など)"


def _hid_sub(d) -> tuple[str, str]:
    n = d.name or d.desc
    if (d.cls or "").lower() == "keyboard":
        return "キーボード", "キーボード機能"
    if (d.cls or "").lower() == "mouse":
        return "マウス", "マウス機能"
    if _kw(n, "コンシューマー"):
        return "サブ機能", "メディアキー (音量・再生など)"
    if _kw(n, "システム コントローラー"):
        return "サブ機能", "電源/スリープ キー"
    if _kw(n, "ベンダー定義"):
        return "サブ機能", "メーカー独自の制御チャネル"
    if _kw(n, "ゲーム"):
        return "ゲームパッド", "ゲーム コントローラー機能"
    return "サブ機能", "HID 機能"
