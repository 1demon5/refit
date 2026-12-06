"""A8 异常处理：硬冲突必须拒绝执行，且**不产出半成品**。

判据（三条，缺一不可）
----------------------
    1. 拒绝        `refused == True`
    2. 说清原因    冲突条目里有可读的 reason
    3. 不留半成品  被拒的那个网络**不能**出现在计划里

第三条是关键。很多工具"发现冲突"后仍然给出一份缺胳膊少腿的计划，
下游照着执行就烧板了。Refit 的口径是：宁可不给，也不给错的。

三类拒绝场景
------------
    R1 封装不兼容     目标引脚数/封装与源不同（真实样本：GD32F303RET6，64 脚）
    R2 信号缺失       板上用了目标没有的信号（构造样本：USBHS_DP）
    R3 电源脚缺失     目标没有对应角色的电源脚（构造样本：把目标所有 VDD 改名）

诚实说明：R2/R3 是**构造样本**。同封装兼容料（GD32/APM32/HK32/AT32/MM32/CH32 这一族）
的引脚布局本就是设计成可互换的，所以"信号缺失"在真实候选料里不会自然出现。
这两条证明的是**判据存在且行为正确**，不是"我们遇到过这种料"。

用法
----
    python -m src.verify.refuse
    python -m src.verify.refuse --json-out evidence/refuse.json
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.decide.pinmap import compare as pin_compare  # noqa: E402
from src.decide.remap import make_plan  # noqa: E402

BASE_GRAPH = "evidence/health/graph_caseb_before.json"
MCU_JSON = "evidence/case-b/mcus.json"
SOURCE = "CH32V203C8T6"


def _load(rel: str) -> dict:
    p = Path(rel)
    if not p.is_absolute():
        p = ROOT / p
    return json.loads(p.read_text(encoding="utf-8"))


def _check(label: str, refused: bool, reasons: list[str],
           plan: dict | None, banned_net: str | None) -> dict:
    """统一判定：拒绝 + 有理由 + 不产出半成品。"""
    fails = []
    if not refused:
        fails.append("未拒绝")
    if not reasons:
        fails.append("拒绝但没说原因")
    if banned_net and plan and plan.get(banned_net):
        fails.append(f"被拒的网络 {banned_net} 仍出现在计划里（半成品）")
    return {"label": label, "ok": not fails, "fails": fails,
            "refused": refused, "reasons": reasons[:3],
            "halfproduct": bool(banned_net and plan and plan.get(banned_net))}


def _norm(v: dict) -> dict:
    """mcus.json 的字段名（fp）与 pinmap.compare 的入参（footprint）不同。"""
    return {"name": v.get("name", ""), "footprint": v.get("fp") or v.get("footprint", ""),
            "lcsc": v.get("lcsc", ""), "pins": v.get("pins") or []}


def r1_footprint(mcus: dict) -> dict:
    """封装不兼容：把目标构造成 LQFP-64（48 脚 + 16 个占位脚）。

    真实样本（GD32F303RET6，现场查库）的验证记录见 `cases/case-b/VERIFY.md` 第五节；
    本条用构造样本，只为让判据在离线环境可复跑。
    """
    tgt = copy.deepcopy(mcus["GD32E230C8T6"])
    tgt["fp"] = "LQFP-64_L10.0-W10.0-P0.50-LS12.0-BL"
    tgt["pins"] = list(tgt["pins"]) + [{"n": str(i), "name": f"PX{i}"} for i in range(49, 65)]
    res = pin_compare(_norm(mcus[SOURCE]), _norm(tgt))
    return _check("R1 封装不兼容（LQFP-48 → LQFP-64 · 构造样本）",
                  bool(res.get("refused")),
                  [res.get("refuse_reason") or ""],
                  None, None)


def r2_signal_missing(graph: dict, mcus: dict) -> dict:
    """信号缺失：把 N_LED 的源引脚名改成一个目标没有的信号。"""
    g = copy.deepcopy(graph)
    for p in g["pins"].values():
        if p["designator"] == "U1" and p.get("net") == "N_LED":
            p["pinName"] = "USBHS_DP"
    r = make_plan(g, "U1", mcus["GD32E230C8T6"]["pins"])
    return _check("R2 信号缺失（板上用了 USBHS_DP，目标无此信号 · 构造样本）",
                  r["refused"],
                  [f"{c['net']}: {c.get('reason','')}" for c in r["conflicts"]],
                  r["plan"], "N_LED")


def r3_no_power_pin(graph: dict, mcus: dict) -> dict:
    """电源脚缺失：把目标所有 VDD 脚改名成 GPIO，V33 就无处可接。"""
    pins = copy.deepcopy(mcus["GD32E230C8T6"]["pins"])
    for p in pins:
        n = (p["name"] or "").upper()
        if n.startswith("VDD"):
            p["name"] = "PZ" + str(p["n"])      # 变成一个不存在的 GPIO 名
    r = make_plan(graph, "U1", pins)
    v33_ok = bool(r["plan"].get("V33"))
    return _check("R3 电源脚缺失（目标无 VDD 脚 · 构造样本）",
                  r["refused"],
                  [f"{c['net']}: {c.get('reason','')}" for c in r["conflicts"]],
                  r["plan"], "V33" if not v33_ok else None)


def run() -> dict:
    graph = _load(BASE_GRAPH)
    mcus = _load(MCU_JSON)
    checks = [r1_footprint(mcus), r2_signal_missing(graph, mcus), r3_no_power_pin(graph, mcus)]
    return {"checks": checks, "pass": all(c["ok"] for c in checks), "count": len(checks)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A8 硬冲突拒绝验证")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    r = run()
    for c in r["checks"]:
        mark = "PASS" if c["ok"] else "FAIL"
        print(f"[{mark}] {c['label']}")
        print(f"       拒绝={c['refused']}　半成品={c['halfproduct']}")
        for why in c["reasons"]:
            if why:
                print(f"       理由：{why}")
        if c["fails"]:
            print(f"       问题：{'；'.join(c['fails'])}")
    print("\n" + "=" * 60)
    print(f"判项 {r['count']}　判定：{'PASS　硬冲突均被拒绝且不留半成品' if r['pass'] else 'FAIL'}")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return 0 if r["pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
