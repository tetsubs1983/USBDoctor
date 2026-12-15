"""イベントログからの診断 (Kernel-PnP の構成ログ)."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass

import usb_core as uc

EVENT_LABELS = {
    400: "構成 (ドライバー設定)", 410: "開始", 411: "開始に失敗", 420: "削除", 430: "追加のインストールが必要",
    440: "ドライバー変更", 441: "ドライバー変更", 442: "ドライバー変更待ち",
}

SCRIPT = r"""
$ids=@(__IDS__)
$ev=Get-WinEvent -LogName 'Microsoft-Windows-Kernel-PnP/Configuration' -MaxEvents 6000 -ErrorAction SilentlyContinue
$out=@()
foreach($e in $ev){
  $m=$e.Message
  foreach($id in $ids){
    if($m.IndexOf($id,[StringComparison]::OrdinalIgnoreCase) -ge 0){
      $st=''; if($m -match '(0x[0-9A-Fa-f]{8})'){ $st=$Matches[1] }
      $drv=''; if($m -match '(?m)^\s*(?:ドライバー名|Driver Name):\s*(\S+)'){ $drv=$Matches[1] }
      $pb=''; if($m -match '(?m)^\s*(?:問題|Problem):\s*(\S+)'){ $pb=$Matches[1] }
      $out += [pscustomobject]@{T=$e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss'); Id=$e.Id; Dev=$id; Drv=$drv; St=$st; Pb=$pb}
      break
    }
  }
  if($out.Count -ge 200){ break }
}
ConvertTo-Json -InputObject @($out) -Compress
"""


@dataclass
class PnpEvent:
    time: str
    id: int
    device: str
    driver: str
    status: str
    problem: str

    @property
    def label(self) -> str:
        return EVENT_LABELS.get(self.id, f"イベント {self.id}")


def device_events(instance_ids: list[str]) -> list[PnpEvent]:
    ids = ",".join(uc._psq(i) for i in instance_ids if i)
    rc, out = uc._ps(SCRIPT.replace("__IDS__", ids), timeout=120)
    data = uc.json_line(out)
    if data is None:
        return []
    if isinstance(data, dict):
        data = [data]
    return [PnpEvent(d.get("T", ""), int(d.get("Id", 0)), d.get("Dev", ""), d.get("Drv", ""), d.get("St", ""),
                     d.get("Pb", "")) for d in data]


NTSTATUS = {
    "0xC0000001": "一般的な失敗", "0xC000009A": "リソース不足", "0xC0000034": "見つからない",
    "0xC0000010": "無効な要求", "0xC00000B5": "タイムアウト", "0xC000000E": "デバイスが存在しない",
    "0xC0000185": "I/O デバイス エラー", "0xC0000184": "デバイス状態が不正", "0xC000009D": "デバイスが接続されていない",
    "0xC0000056": "削除処理中", "0xC0000022": "アクセス拒否",
}


def summarize(events: list[PnpEvent]) -> list[str]:
    """イベント履歴から読み取れることを文章にする。"""
    if not events:
        return ["この機器に関する記録は見つかりませんでした。"]
    lines = []
    fails = [e for e in events if e.id == 411]
    removes = [e for e in events if e.id == 420]
    if fails:
        lines.append(f"開始の失敗が {len(fails)} 回記録されています（最新 {fails[0].time}、最初 {fails[-1].time}）。")
        codes = {e.problem for e in fails if e.problem}
        for c in codes:
            try:
                lines.append(f"  失敗の内容: {uc.problem_text(int(c, 16))[0]}")
            except ValueError:
                pass
        stat = {e.status for e in fails if e.status}
        for s in stat:
            lines.append(f"  失敗の状態コード {s}: {NTSTATUS.get(s.upper().replace('0X', '0x'), '詳細不明')}")
    if fails and removes and removes[0].time < fails[0].time:
        lines.append("削除→再検出のあとも同じ失敗が繰り返されています。ドライバーではなく、"
                     "ケーブル・ポート・電源・機器本体側の問題の可能性が高いです。")
    changes = [e for e in events if e.id in (400, 440, 441)]
    drvs = []
    for e in changes:
        if e.driver and e.driver not in drvs:
            drvs.append(e.driver)
    if len(drvs) > 1:
        lines.append("使われたドライバーの履歴: " + " ← ".join(drvs[:5]))
    if not fails:
        lines.append("開始の失敗は記録されていません。")
    return lines
