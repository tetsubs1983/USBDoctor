"""修復手順 v2: 症状を診断して、効きそうな手順だけを影響の小さい順に試す.

症状の分類
  disabled : 無効化されている (コード 22)
  enum     : 機器が応答しない (不明な USB デバイス / ポートが列挙失敗)
  power    : 過電流・電力不足
  stopped  : 機器は認識されたが動作停止 (コード 43/10 など)
  driver   : ドライバーの問題 (コード 28/31/39/52 など)
"""
from __future__ import annotations

from typing import Callable

import usb_core as uc
import usb_info as ui

Log = Callable[[str], None]

DRIVER_CODES = {1, 3, 18, 19, 24, 28, 31, 32, 37, 39, 40, 41, 48, 52}


def diagnose(dev: uc.UsbDevice) -> str:
    if dev.problem == 22:
        return "disabled"
    u = dev.usb
    if u and u.conn_status in (4, 5):
        return "power"
    if dev.vid == "0000" or (u and u.conn_status in (2, 3)):
        return "enum"
    if dev.problem in DRIVER_CODES:
        return "driver"
    return "stopped"


DIAG_TEXT = {
    "disabled": "機器が無効化されています",
    "enum": "機器がハブの問い合わせに応答していません（通信・接触・電源レベルの問題）",
    "power": "過電流または電力不足でポートが止められています",
    "stopped": "機器は認識されたものの動作が止まっています",
    "driver": "ドライバーの読み込み・設定に問題があります",
}


def _ok_now(iid: str) -> tuple[bool, uc.UsbDevice | None]:
    d = uc.current_state(iid)
    if d is None:
        return False, None
    return d.present and d.problem == 0, d


def _find_replacement(old: uc.UsbDevice) -> uc.UsbDevice | None:
    """同じポートに別インスタンス (= 本来の機器) が正常に現れたか探す。"""
    if not old.location:
        return None
    for d in uc.enumerate_usb(include_phantom=False).values():
        if d.instance_id.upper() == old.instance_id.upper() or "&MI_" in d.instance_id.upper():
            continue
        if d.location == old.location and d.parent.upper() == old.parent.upper() and d.problem == 0:
            return d
    return None


def describe(d: uc.UsbDevice | None) -> str:
    if d is None:
        return "デバイスが見つかりません (取り外された可能性があります)"
    if not d.present:
        return "未接続"
    if d.problem == 0:
        return "正常に動作しています"
    return uc.problem_text(d.problem)[0]


def _check(dev: uc.UsbDevice, log: Log, wait: float = 3.0) -> bool:
    uc.wait_settle(wait)
    good, cur = _ok_now(dev.instance_id)
    if good:
        log(f"  ✔ 復旧しました: {cur.display_name}")
        return True
    rep = _find_replacement(dev)
    if rep:
        log(f"  ✔ 正しく認識し直されました: {rep.display_name}")
        return True
    if cur is None or not cur.present:
        uc.rescan()
        uc.wait_settle(2.0)
        good, cur = _ok_now(dev.instance_id)
        if good:
            log("  ✔ 復旧しました")
            return True
        rep = _find_replacement(dev)
        if rep:
            log(f"  ✔ 正しく認識し直されました: {rep.display_name}")
            return True
    log(f"      → まだ改善しません ({describe(cur)})")
    return False


def _remove_and_scan(iid: str) -> tuple[bool, str]:
    ok1, out1 = uc.remove_device(iid)
    uc.wait_settle(1.5)
    ok2, out2 = uc.rescan()
    return ok1 and ok2, "\n".join(x for x in (out1, out2) if x)


def _clean_same_ghosts(dev: uc.UsbDevice, log: Log) -> tuple[bool, str]:
    """同じ VID:PID (または同じポートの不明デバイス) の古い未接続登録を消す。"""
    devs = uc.enumerate_usb(include_phantom=True)
    targets = []
    for d in devs.values():
        if d.present:
            continue
        if dev.vid and dev.vid != "0000" and d.vid == dev.vid and d.pid == dev.pid:
            targets.append(d)
        elif dev.vid == "0000" and d.vid == "0000":
            targets.append(d)
    n = 0
    for d in targets:
        ok, _ = uc.remove_device(d.instance_id, subtree=True)
        n += ok
    uc.rescan()
    return True, f"古い登録を {n} 件削除しました" if targets else "古い登録はありませんでした"


def _power_off_chain(dev: uc.UsbDevice) -> tuple[bool, str]:
    """機器と、その上流のハブの省電力オフ。"""
    ids = [dev.instance_id]
    cur = uc.current_state(dev.parent) if dev.parent else None
    guard = 0
    while cur and cur.instance_id.upper().startswith("USB\\") and guard < 6:
        ids.append(cur.instance_id)
        cur = uc.current_state(cur.parent) if cur.parent else None
        guard += 1
    return uc.set_device_power_saving(ids, allow=False)


def _cycle(dev: uc.UsbDevice) -> tuple[bool, str]:
    port = ui.port_of(dev)
    if not port or not dev.parent:
        return False, "ポート番号が分からないためスキップします"
    return ui.cycle_port(dev.parent, port)


def _install_best_driver(dev: uc.UsbDevice) -> tuple[bool, str]:
    import usb_drivers as udr
    try:
        cands = udr.list_drivers(dev.instance_id)
    except OSError as e:
        return False, str(e)
    best = next((c for c in cands if c.best), None)
    if not best:
        return False, "この PC に合うドライバーが見つかりません"
    return udr.install_driver(dev.instance_id, best)


def plan(dev: uc.UsbDevice, allow_parent_reset: bool = True, allow_power: bool = True,
         allow_ghosts: bool = True) -> list[tuple[str, Callable[[], tuple[bool, str]]]]:
    iid = dev.instance_id
    kind = diagnose(dev)
    parent = uc.current_state(dev.parent) if dev.parent else None
    can_parent = allow_parent_reset and parent and parent.present and \
        parent.instance_id.upper().startswith(("USB\\", "PCI\\"))
    hub_step = (f"接続先ハブを再起動 ({parent.display_name if parent else ''}) ※同じハブの機器も一瞬切断",
                lambda: uc.restart_device(parent.instance_id))
    cycle = ("このポートだけをリセット（抜き差しと同じ・他の機器に影響なし）", lambda: _cycle(dev))
    restart = ("機器を再起動", lambda: uc.restart_device(iid))
    reinstall = ("削除してドライバーを読み込み直す（削除→再検出）", lambda: _remove_and_scan(iid))
    ghosts = ("同じ機器の古い登録を削除して再検出", lambda: _clean_same_ghosts(dev, lambda m: None))
    power = ("機器と上流ハブの省電力（電源オフ）を無効化して再起動",
             lambda: _chain(_power_off_chain(dev), uc.restart_device(iid)))

    steps: list = []
    if kind == "disabled":
        steps = [("無効化を解除（有効化）", lambda: uc.enable_device(iid)), restart]
    elif kind == "enum":
        steps = [cycle, ("もう一度ポートをリセット（間隔をあけて）", lambda: (uc.wait_settle(2), _cycle(dev))[1])]
        if allow_power:
            steps.append(("上流ハブの省電力を無効化してポートをリセット",
                          lambda: _chain(_power_off_chain(dev), _cycle(dev))))
        if can_parent:
            steps.append(hub_step)
        if allow_ghosts:
            steps.append(ghosts)
    elif kind == "power":
        steps = [cycle]
        if can_parent:
            steps.append(hub_step)
    elif kind == "stopped":
        steps = [restart, cycle, reinstall]
        if allow_power:
            steps.append(power)
        if can_parent:
            steps.append(hub_step)
    else:  # driver
        steps = [restart, reinstall]
        if allow_ghosts:
            steps.append(ghosts)
        steps.append(("この PC で最も適したドライバーを入れ直す", lambda: _install_best_driver(dev)))
        steps.append(cycle)
    return steps


def _chain(*results: tuple[bool, str]) -> tuple[bool, str]:
    return all(r[0] for r in results), "\n".join(r[1] for r in results if r[1])


def repair_device(dev: uc.UsbDevice, log: Log, allow_parent_reset: bool = True, allow_power: bool = True,
                  allow_ghosts: bool = True) -> bool:
    log(f"■ 修復開始: {dev.display_name}")
    log(f"  状態: {describe(dev)}")
    kind = diagnose(dev)
    log(f"  診断: {DIAG_TEXT[kind]}")
    steps = plan(dev, allow_parent_reset, allow_power, allow_ghosts)
    log(f"  手順: {len(steps)} 段階（影響の小さい順に試し、直った時点で止めます）")

    for n, (label, fn) in enumerate(steps, start=1):
        log(f"  [{n}/{len(steps)}] {label}…")
        try:
            ok, out = fn()
        except Exception as e:  # noqa: BLE001
            ok, out = False, f"エラー: {e}"
        if out:
            log("      " + _short(out))
        if _check(dev, log, wait=4.0 if "ポート" in label else 3.0):
            return True

    log("  ✘ ソフトウェア側の操作では復旧できませんでした。")
    _advice(dev, kind, log)
    return False


def _advice(dev: uc.UsbDevice, kind: str, log: Log):
    _, hint = uc.problem_text(dev.problem)
    log("    ヒント: " + hint)
    if kind in ("enum", "power"):
        log("    ※ 機器から正しい応答が返ってきていない／電気的な問題の状態です。")
        log("      ・ケーブルを抜き差し／別のケーブルに交換（充電専用ケーブルに注意）")
        log("      ・PC 本体の別ポートに直接挿す（フロントパネルやハブを避ける）")
        log("      ・セルフパワー（電源付き）ハブを使う／機器側の電源を入れ直す")
        log("      ・それでも直らない場合は、機器本体の故障の可能性があります")
    if kind == "driver":
        log("    ※「ドライバー管理」から別のドライバーへの切り替え・Windows Update での検索・"
            "メーカー配布の INF の適用ができます。")
    if kind == "stopped":
        log("    ※ 特定のドライバー版で発生する場合は「ドライバー管理」で別の版や Windows 標準ドライバーに切り替えてみてください。")


def repair_all(devices: list[uc.UsbDevice], log: Log, allow_parent_reset: bool = True) -> tuple[int, int]:
    fixed = 0
    log("ハードウェア変更をスキャンしています…")
    uc.rescan()
    uc.wait_settle(2.0)
    for d in devices:
        cur = uc.current_state(d.instance_id)
        if cur and cur.present and cur.problem == 0:
            log(f"■ {d.display_name}: 再スキャンで復旧しました")
            fixed += 1
            continue
        if cur is None or not cur.present:
            continue
        cur.usb = d.usb
        if repair_device(cur, log, allow_parent_reset):
            fixed += 1
        log("")
    return fixed, len(devices)


def clean_phantoms(devices: list[uc.UsbDevice], log: Log) -> int:
    n = 0
    for d in devices:
        if d.present:
            continue
        ok, out = uc.remove_device(d.instance_id, subtree=False)
        if ok:
            n += 1
            log(f"  削除: {d.display_name}")
        else:
            log(f"  失敗: {d.display_name}  {_short(out)}")
    return n


def _short(s: str, n: int = 300) -> str:
    s = " ".join(line.strip() for line in (s or "").splitlines() if line.strip())
    for head in ("Microsoft PnP ユーティリティ", "Microsoft PnP Utility"):
        if s.startswith(head):
            s = s[len(head):].strip()
    return s if len(s) <= n else s[:n] + "…"
