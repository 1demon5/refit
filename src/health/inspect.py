"""电气裕量体检：4 条可程序化判定的规则 + 1 条启发式建议。

设计原则（与方案一致）：
    - 只做「网表里能算出来的」事，参数缺失就明说不可判，不猜
    - 每条规则输出可复现的定位（位号 / 引脚 / 网络 / 数值），不输出"建议检查一下"
    - 严重度分 error / warn：error = 会烧板或必然失效；warn = 规范性问题

规则清单与可行性（实测库字段支持情况）：

    R1 CAP_VOLTAGE_DERATING   电容耐压不足（含 20% 降额）        可用：电容有 Voltage Rating
    R2 SUPPLY_OUT_OF_RANGE    器件供电超出规格范围                可用：IC 有 Voltage - Supply
    R3 MISSING_DECOUPLING     电源脚无就近去耦电容                可用：纯结构判断
    R4 PULLUP_DOMAIN_MISMATCH 上拉电压超出被上拉器件输入耐压      可用：同上
    -- 以下两条【不可用】，在本实现中显式跳过，不假装能判 --
    R5 MOS_SOA                三极管/MOS 无 Vds/Vce/Id 参数      库中 BC847C 只有型号名，无电气参数
    R6 DC_BIAS_DERATING       电容 DC-Bias 曲线                   库中无曲线数据，只能用耐压×0.8 近似

输入：design.graph.json（由 src/ingest/build_graph.py 生成）+ constraints.json（电压域账本）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# ---------------- 电压解析 ----------------

UNIT = {"v": 1.0, "mv": 0.001, "kv": 1000.0}


def parse_voltage(text: str) -> float | None:
    """'35V' → 35.0；'3V~15V' 取上限；'100mV' → 0.1"""
    if not text:
        return None
    s = str(text).replace("～", "~").replace("−", "-")
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(kV|mV|V)", s, re.I)
    if not nums:
        return None
    vals = [float(n) * UNIT[u.lower()] for n, u in nums]
    return max(vals) if "~" in s or "-" in s.strip("-") else vals[0]


def parse_range(text: str) -> tuple[float, float] | None:
    """'3V~15V' → (3,15)；'2.7-5.5V' → (2.7,5.5)；单值 → (v,v)"""
    if not text:
        return None
    s = str(text).replace("～", "~")
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(kV|mV|V)", s, re.I)
    if not nums:
        return None
    vals = sorted(float(n) * UNIT[u.lower()] for n, u in nums)
    return (vals[0], vals[-1])


def parse_supply(text: str) -> tuple[float | None, float | None] | None:
    """供电规格：'3V~3.6V' → (3, 3.6)；单值 '6V' → (None, 6)。

    料库里的单值 `Voltage - Supply` 通常是**最高供电电压**，不是一段区间。
    把它当 (6,6) 会把 5V 判成「低于下限 6V」——官方四层样本的 U4 就是这么被误报的。
    所以单值只拿来判上限，下限留空、不猜。
    """
    if not text:
        return None
    s = str(text).replace("～", "~")
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(kV|mV|V)", s, re.I)
    if not nums:
        return None
    vals = sorted(float(n) * UNIT[u.lower()] for n, u in nums)
    if len(vals) == 1:
        return (None, vals[0])
    return (vals[0], vals[-1])


def parse_capacitance(text: str) -> float | None:
    """'10uF' → 10e-6；'100nF' → 100e-9；'1mF' → 1e-3。返回法拉。"""
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(pF|nF|uF|µF|mF|F)", str(text), re.I)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2).lower().replace("µ", "u")
    return n * {"pf": 1e-12, "nf": 1e-9, "uf": 1e-6, "mf": 1e-3, "f": 1.0}[unit]


# ---------------- 电压域账本 ----------------

GND_HINTS = ("GND", "VSS", "AGND", "PGND", "DGND", "0V")
RAIL_PATTERNS = [
    (r"(^|_)(3V3|V33|3\.3V)($|_)", 3.3),
    (r"(^|_)(5V|V5|VBUS|VIN|VCC5)($|_)", 5.0),
    (r"(^|_)(VBAT|VBATT|V_BAT)($|_)", 3.7),
    (r"(^|_)(12V|V12)($|_)", 12.0),
    (r"(^|_)(1V8|V18)($|_)", 1.8),
]


def is_gnd(net: str) -> bool:
    return any(h in net.upper() for h in GND_HINTS)


def infer_rails(nets: list[str], overrides: dict | None = None) -> dict[str, float]:
    """从网络名推断电压域；overrides 为人工确认过的值（优先级最高）。"""
    rails: dict[str, float] = {}
    for n in nets:
        if is_gnd(n):
            continue
        v = None
        for pat, volt in RAIL_PATTERNS:
            if re.search(pat, n.upper()):
                v = volt
                break
        if v is not None:
            rails[n] = v
    if overrides:
        for k, v in overrides.items():
            if k in nets:
                rails[k] = float(v)
    return rails


# ---------------- 规则引擎 ----------------

def _pins_of(graph: dict, designator: str) -> list[dict]:
    return [p for p in graph["pins"].values() if p["designator"] == designator]


def _props_comp(graph: dict) -> dict:
    """build_graph 已把常用属性提平到组件上；这里补齐 Value/Voltage Rating 等原始 props。"""
    return graph.get("components", {})


def nets_of(graph: dict, designator: str) -> dict[str, str]:
    """{网络名: 引脚号}——同一器件可能多脚同网，取第一个。"""
    out: dict[str, str] = {}
    for p in _pins_of(graph, designator):
        if p.get("net"):
            out.setdefault(p["net"], p["pinNumber"])
    return out


def pins_on_nets(graph: dict, designator: str) -> list[dict]:
    """[{net, pinNumber, pinName}] —— 按引脚逐个列，不能按网络去重。

    踩过的坑：同一器件多脚同网时，若按「网络 → 第一个引脚」建映射，
    VBAT 会被记成 U2.4(RESET) 而不是 U2.8(VDD)，导致"电源脚"判据失效、
    整条 R2 规则静默跳过（漏检却不报错）。
    """
    return [{"net": p["net"], "pinNumber": p["pinNumber"], "pinName": p.get("pinName") or ""}
            for p in _pins_of(graph, designator) if p.get("net")]


def rule_cap_derating(graph: dict, rails: dict[str, float], factor: float = 1.2) -> list[dict]:
    """R1：电容耐压 × factor 必须 ≥ 所接网络的电压。"""
    out = []
    comps = graph["components"]
    for d, c in comps.items():
        vrate = parse_voltage(c.get("voltageRating") or "")
        cap = parse_capacitance(c.get("value") or "")
        if vrate is None or cap is None:
            continue
        nets = nets_of(graph, d)
        for net in nets:
            u = rails.get(net)
            if u is None:
                continue
            need = u * factor
            if vrate + 1e-9 < need:
                out.append({
                    "rule": "CAP_VOLTAGE_DERATING", "severity": "error",
                    "ref": d, "net": net,
                    "detail": f"耐压 {vrate:g}V < 网络 {net}({u:g}V) × 降额 {factor} = {need:.1f}V"
                              f"　容值 {c.get('value')}",
                    "suggest": f"换耐压 ≥{need:.0f}V 的同容值电容",
                })
    return out


def rule_supply_range(graph: dict, rails: dict[str, float]) -> list[dict]:
    """R2：器件电源脚所接网络的电压必须在 Voltage - Supply 范围内。

    单值规格当**上限**用（见 `parse_supply`）：料库里写「6V」是最大供电电压，
    不是「下限 6V」。下限只有写了区间的器件才判。
    """
    out = []
    for d, c in graph["components"].items():
        rng = parse_supply(c.get("voltageSupply") or "")
        if rng is None:
            continue
        vmin, vmax = rng
        spec = f"{vmin:g}~{vmax:g}V" if vmin is not None else f"上限 {vmax:g}V"
        for pp in pins_on_nets(graph, d):
            net, pin, pname = pp["net"], pp["pinNumber"], pp["pinName"]
            u = rails.get(net)
            if u is None:
                continue
            if not POWER_PIN_RE.match(pname) or BAT_PIN_RE.match(pname):
                continue        # 电池端子/信号脚不按供电范围判
            if vmax is not None and u > vmax + 1e-9:
                out.append({"rule": "SUPPLY_OUT_OF_RANGE", "severity": "error", "ref": d, "net": net,
                            "detail": f"{d}.{pin} 接 {net}({u:g}V)，器件供电{spec}，超上限",
                            "suggest": "改接合规电压域，或换宽压器件"})
            elif vmin is not None and u < vmin - 1e-9:
                out.append({"rule": "SUPPLY_OUT_OF_RANGE", "severity": "error", "ref": d, "net": net,
                            "detail": f"{d}.{pin} 接 {net}({u:g}V)，器件供电{spec}，低于下限",
                            "suggest": "提高供电电压或换低压器件"})
    return out


# 只认「电源输入脚」。刻意排除 BAT —— 电池端子接的是电芯（2.9~4.2V），
# 与 IC 的 Voltage - Supply（指 VCC 输入范围）不是一回事，混在一起会误报。
# 实测教训：TP4056 的 BAT 脚接 3.7V 锂电，被 v1 规则判成「低于供电下限 4.5V」。
POWER_PIN_RE = re.compile(r"^(VDD|VCC|VIN|V\+|VDDA|AVDD|DVDD|VDDIO|IOVDD)", re.I)
BAT_PIN_RE = re.compile(r"^BAT", re.I)


def rule_decoupling(graph: dict, rails: dict[str, float], min_cap: float = 100e-9) -> list[dict]:
    """R3：每个 IC 的电源脚所在网络，必须有一颗 ≥100nF 的电容接到地。"""
    out = []
    comps = graph["components"]
    caps = {d: c for d, c in comps.items()
            if parse_capacitance(c.get("value") or "") is not None}
    for d, c in comps.items():
        if parse_capacitance(c.get("value") or "") is not None:
            continue                      # 电容自己不算 IC
        if not any(POWER_PIN_RE.match(p.get("pinName") or "") for p in _pins_of(graph, d)):
            continue
        for pp in pins_on_nets(graph, d):
            net, pin = pp["net"], pp["pinNumber"]
            if net not in rails or not POWER_PIN_RE.match(pp["pinName"]):
                continue
            ok = False
            for cd, cc in caps.items():
                if parse_capacitance(cc.get("value") or "") < min_cap:
                    continue
                cnets = nets_of(graph, cd)
                if net in cnets and any(is_gnd(n) for n in cnets):
                    ok = True
                    break
            if not ok:
                out.append({"rule": "MISSING_DECOUPLING", "severity": "warn", "ref": d, "net": net,
                            "detail": f"{d}.{pin}({net}) 上找不到 ≥100nF 且另一端接地的去耦电容",
                            "suggest": f"在 {net} 与 GND 之间加 100nF"})
    return out


def rule_pullup_domain(graph: dict, rails: dict[str, float]) -> list[dict]:
    """R4：电阻一端接轨、另一端接信号时，轨电压是否超出该信号上器件的**供电上限**。

    这条只能给 warn，不能给 error：`Voltage - Supply` 是芯片自己的供电上限，
    不等于它 IO 的输入耐压。5V 上拉 3.3V 器件在 I2C 上很常见（引脚 5V 耐受），
    按供电上限直接判 error 会把正常设计打成缺陷。
    """
    out = []
    comps = graph["components"]
    for d, c in comps.items():
        val = c.get("value") or ""
        if not re.search(r"Ω|ohm|R$", str(val), re.I):
            continue
        nets = nets_of(graph, d)
        rail_nets = [n for n in nets if n in rails]
        sig_nets = [n for n in nets if n not in rails and not is_gnd(n)]
        if len(rail_nets) != 1 or not sig_nets:
            continue
        u = rails[rail_nets[0]]
        for s in sig_nets:
            for od, oc in comps.items():
                if od == d:
                    continue
                rng = parse_supply(oc.get("voltageSupply") or "")
                if rng is None or s not in nets_of(graph, od):
                    continue
                vmax = rng[1]
                if vmax is not None and u > vmax + 1e-9:
                    out.append({"rule": "PULLUP_DOMAIN_MISMATCH", "severity": "warn",
                                "ref": d, "net": s,
                                "detail": f"{d} 把 {s} 上拉到 {rail_nets[0]}({u:g}V)，"
                                          f"高于 {od} 的供电上限 {vmax:g}V；"
                                          f"{od} 这个脚是否 5V 耐受要查手册",
                                "suggest": f"查 {od} 数据手册的引脚耐压；不耐受就改上拉到 ≤{vmax:g}V 的轨，"
                                           "或加电平转换"})
    return out


def rule_input_protection(graph: dict, rails: dict[str, float]) -> list[dict]:
    """R6（启发式）：输入轨上是否有保险丝/二极管类保护件。仅作 warn。"""
    out = []
    comps = graph["components"]
    inputs = [n for n in rails if re.search(r"(VBUS|VIN|^5V|_5V)", n.upper())]
    for net in inputs:
        members = [d for d in comps if net in nets_of(graph, d)]
        guard = [d for d in members
                 if re.match(r"^F\d", d) or
                 any(k in (comps[d].get("value") or "").upper() for k in ("FUSE", "PTC", "保险"))]
        if not guard:
            out.append({"rule": "INPUT_PROTECTION", "severity": "warn", "ref": "-", "net": net,
                        "detail": f"输入轨 {net} 上未发现保险丝/PTC（成员：{', '.join(sorted(members))}）",
                        "suggest": "串一颗 PTC 或加反接保护"})
    return out


UNSUPPORTED = [
    {"rule": "MOS_SOA", "reason": "库中三极管/MOS 无 Vds/Vce/Id 参数（实测 BC847C 仅有型号名）"},
    {"rule": "DC_BIAS_DERATING", "reason": "库中无 DC-Bias 曲线，只能用耐压×0.8 近似；已在 R1 中以 1.2 降额覆盖"},
]


def inspect(graph: dict, rails: dict[str, float], factor: float = 1.2) -> dict:
    findings: list[dict] = []
    findings += rule_cap_derating(graph, rails, factor)
    findings += rule_supply_range(graph, rails)
    findings += rule_decoupling(graph, rails)
    findings += rule_pullup_domain(graph, rails)
    findings += rule_input_protection(graph, rails)
    errs = [f for f in findings if f["severity"] == "error"]
    warns = [f for f in findings if f["severity"] == "warn"]
    return {
        "rails": rails,
        "findings": findings,
        "summary": {"total": len(findings), "error": len(errs), "warn": len(warns),
                    "by_rule": _count(findings)},
        "unsupported": UNSUPPORTED,
    }


def _count(items: list[dict]) -> dict:
    d: dict[str, int] = {}
    for i in items:
        d[i["rule"]] = d.get(i["rule"], 0) + 1
    return d


def report(res: dict) -> list[str]:
    lines = []
    lines.append("电压域账本：" + ("　".join(f"{k}={v:g}V" for k, v in sorted(res["rails"].items())) or "（空）"))
    s = res["summary"]
    lines.append(f"体检结论：{s['total']} 项　error {s['error']}　warn {s['warn']}")
    if s["by_rule"]:
        lines.append("按规则：" + "　".join(f"{k} {v}" for k, v in sorted(s["by_rule"].items())))
    for f in res["findings"]:
        tag = "ERROR" if f["severity"] == "error" else "WARN "
        lines.append(f"  [{tag}] {f['rule']:<24} {f['ref']:<6} {f['detail']}")
    if res["unsupported"]:
        lines.append("")
        lines.append("显式跳过（库中无参数，不假装能判）：")
        for u in res["unsupported"]:
            lines.append(f"  {u['rule']:<20} {u['reason']}")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="电气裕量体检")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--constraints", default=None, help="电压域账本 JSON（可选，缺省按网名推断）")
    ap.add_argument("--factor", type=float, default=1.2, help="电容耐压降额系数，默认 1.2")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--write-constraints", default=None, help="把推断出的电压域写成账本 JSON")
    a = ap.parse_args(argv)

    graph = json.loads(Path(a.graph).read_text(encoding="utf-8"))
    overrides = {}
    if a.constraints and Path(a.constraints).exists():
        overrides = json.loads(Path(a.constraints).read_text(encoding="utf-8")).get("rails", {})
    rails = infer_rails(list(graph["nets"]), overrides)
    res = inspect(graph, rails, a.factor)

    if a.write_constraints:
        Path(a.write_constraints).parent.mkdir(parents=True, exist_ok=True)
        Path(a.write_constraints).write_text(json.dumps({
            "rails": rails,
            "source": "由网络名推断（RAIL_PATTERNS）",
            "confirmed": False,
            "note": "confirmed=false 表示尚未人工确认；确认后把人工核对的值写进 rails 并置 true",
        }, ensure_ascii=False, indent=1), encoding="utf-8")

    if not a.quiet:
        print("\n".join(report(res)))
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if res["summary"]["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
