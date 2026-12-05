"""外围阻容重算：把「换芯/改规格之后外围要不要跟着改」算成数字，而不是拍脑袋。

三个计算器：

    crystal_load_caps   晶振负载电容 → 两侧电容值（含杂散电容补偿、E24 取值）
    boot_pull           引导脚上下拉阻值合理区间
    adc_divider         分压比 → 电阻取值（按 ADC 量程与目标电压）

一条重要事实（写进报告，避免误导）：
    **晶振负载电容由「晶体规格 CL + 板级杂散电容」决定，与 MCU 型号无关。**
    所以单纯换芯不会改变负载电容；只有当晶体本身或板级杂散变了才需要重算。
    本模块因此把「输入规格」显式独立出来（spec.json），不假装它跟 MCU 绑定。

用法：
    python -m src.decide.peripheral --graph evidence/case-d/g_before.json \
        --spec '{"crystal":{"cl_pf":12,"c_stray_pf":5}}' --out evidence/case-d/peripheral.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# E24 常用容值（pF），用于把算出来的理论值落到能买到的料上
E24_PF = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2,
          10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82, 100]


def nearest_e24(pf: float) -> float:
    return min(E24_PF, key=lambda v: abs(v - pf))


def parse_pf(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(pF|nF|uF|µF)", str(text or ""), re.I)
    if not m:
        return None
    n = float(m.group(1))
    u = m.group(2).lower().replace("µ", "u")
    return n * {"pf": 1.0, "nf": 1e3, "uf": 1e6}[u]


def crystal_load_caps(cl_pf: float, c_stray_pf: float = 5.0, ppm_per_pf: float = 15.0) -> dict:
    """CL = C1*C2/(C1+C2) + Cstray；两侧对称时 CL = C/2 + Cstray → C = 2*(CL - Cstray)。"""
    ideal = 2.0 * (cl_pf - c_stray_pf)
    if ideal <= 0:
        raise ValueError(f"CL={cl_pf}pF 小于杂散 {c_stray_pf}pF，规格不合理")
    pick = nearest_e24(ideal)
    achieved = pick / 2.0 + c_stray_pf
    return {
        "cl_target_pf": cl_pf, "c_stray_pf": c_stray_pf,
        "c_ideal_pf": round(ideal, 2), "c_pick_pf": pick,
        "cl_achieved_pf": round(achieved, 2),
        "error_pf": round(achieved - cl_pf, 2),
        # 频率牵引灵敏度：AT 切 8MHz 晶体约 10~20 ppm/pF，取中值 15 并允许覆盖
        "ppm_per_pf": ppm_per_pf,
        "ppm_estimate": round((achieved - cl_pf) * ppm_per_pf, 1),
    }


def boot_pull(r_ohm: float) -> dict:
    """引导脚上下拉：太小费电、太大易受干扰。工程常用 1k~100k。"""
    ok = 1_000 <= r_ohm <= 100_000
    return {"r_ohm": r_ohm, "range": "1k~100k", "ok": ok,
            "note": "10k 为常用值；若带复位电容需按 RC 时间常数另算"}


def adc_divider(v_target: float, v_ref: float, r_top_pref: float = 10_000) -> dict:
    """把 v_target 分到 ≤ v_ref：R_bot/(R_top+R_bot) = v_target/v_ref。"""
    if v_target <= v_ref:
        return {"need_divider": False, "note": f"{v_target}V ≤ 量程 {v_ref}V，直连即可"}
    ratio = v_ref / v_target
    r_bot = r_top_pref * ratio / (1 - ratio)
    return {"need_divider": True, "ratio": round(ratio, 4),
            "r_top": r_top_pref, "r_bot": round(r_bot, 1),
            "v_at_adc": round(v_target * ratio, 3)}


# ---------------- 板级重算 ----------------

def nets_of(graph, d):
    return {p["net"] for p in graph["pins"].values() if p["designator"] == d and p.get("net")}


def look_around(board: dict) -> dict:
    """从图里找出晶振、负载电容、引导脚上下拉电阻，作为「现状」。"""
    comps = board["components"]
    xtal = next((d for d in comps if re.match(r"^Y\d", d)), None)
    caps = {}
    if xtal:
        for d in comps:
            pf = parse_pf(comps[d].get("value"))
            if pf is None:
                continue
            ns = nets_of(board, d)
            if ns & {"XTAL_IN", "XTAL_OUT"}:
                caps[d] = {"value": comps[d].get("value"), "pf": pf, "nets": sorted(ns)}
    pulls = {}
    for d, c in comps.items():
        v = str(c.get("value") or "")
        m = re.match(r"^(\d+(?:\.\d+)?)\s*kΩ$", v.strip())
        if m:
            ns = nets_of(board, d)
            if "N_BOOT" in ns or "N_RST" in ns:
                pulls[d] = {"value": v, "ohm": float(m.group(1)) * 1000, "nets": sorted(ns)}
    return {"crystal": xtal, "load_caps": caps, "pulls": pulls}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="外围阻容重算")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--spec", required=True, help='JSON：{"crystal":{"cl_pf":12,"c_stray_pf":5}}')
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    board = json.loads(Path(a.graph).read_text(encoding="utf-8"))
    spec = json.loads(a.spec) if Path(a.spec).exists() else json.loads(a.spec)

    found = look_around(board)
    eco: list[dict] = []
    report: list[str] = []

    if found["crystal"] and spec.get("crystal"):
        cl = float(spec["crystal"]["cl_pf"])
        stray = float(spec["crystal"].get("c_stray_pf", 5.0))
        calc = crystal_load_caps(cl, stray)
        report.append(f"晶振 {found['crystal']}　目标 CL={cl}pF　杂散={stray}pF")
        report.append(f"  计算：C = 2×(CL − Cstray) = 2×({cl}−{stray}) = {calc['c_ideal_pf']}pF")
        report.append(f"  取 E24 → {calc['c_pick_pf']}pF，实际 CL = {calc['cl_achieved_pf']}pF"
                      f"（偏差 {calc['error_pf']:+}pF ≈ {calc['ppm_estimate']}ppm）")
        for d, info in found["load_caps"].items():
            need = calc["c_pick_pf"]
            if abs(info["pf"] - need) > 1e-9:
                eco.append({"ref": d, "action": "change_value",
                            "from": info["value"], "to": f"{need:g}pF",
                            "reason": f"负载电容应为 {need:g}pF（CL={cl}pF，杂散 {stray}pF）"})
                report.append(f"  ✗ {d} 现为 {info['value']} → 应改 {need:g}pF")
            else:
                report.append(f"  ✓ {d} 现为 {info['value']}，符合")
    else:
        report.append("未发现晶振或未提供晶体规格，跳过负载电容重算")

    for d, info in found["pulls"].items():
        chk = boot_pull(info["ohm"])
        report.append(f"上下拉 {d} = {info['value']}（{','.join(info['nets'])}）→ "
                      f"{'合理' if chk['ok'] else '超出 ' + chk['range']}")
        if not chk["ok"]:
            eco.append({"ref": d, "action": "change_value", "from": info["value"],
                        "to": "10kΩ", "reason": f"阻值超出 {chk['range']}"})

    print("\n".join(report))
    print()
    print(f"ECO：{len(eco)} 项" + ("（无需变更）" if not eco else ""))
    for e in eco:
        print(f"  {e['ref']:<4} {e['from']} → {e['to']}　{e['reason']}")

    result = {"spec": spec, "found": found, "eco": eco,
              "calc": crystal_load_caps(float(spec["crystal"]["cl_pf"]),
                                        float(spec["crystal"].get("c_stray_pf", 5.0)))
              if spec.get("crystal") else None}
    print("\n" + "=" * 52)
    print("判定：" + ("PASS　重算完成，与现状一致，无需变更" if not eco
                     else f"CHANGE　需变更 {len(eco)} 项"))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.out}")
    return 0 if not eco else 3


if __name__ == "__main__":
    raise SystemExit(main())
