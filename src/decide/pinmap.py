"""引脚功能比对：给 Case B（换主控）提供可判定的重映射依据。

问题：
    两个厂家的 MCU 符号，引脚名写法完全不同
        CH32V203C8T6  10:PA0/WKUP/ADC0     5:OSC_IN/PD0    24:VDD_VIO_1
        GD32F303CCT6  10:PA0-WKUP          5:PD0-OSCIN     24:VDD_1
    分隔符一个 '/' 一个 '-'，复用功能后缀也不是一套，字符串直接比会全不匹配。

做法：抽「主信号」再比。
    1) 按 '/' 和 '-' 切 token
    2) 优先认 GPIO 名（PAx/PBx/PCx/PDx）——这是物理引脚的主身份
    3) 其次认电源角色（VDD / VSS / VDDA / VSSA / VBAT），并归一化拆脚编号（VDD_1 → VDD）
    4) 都没有才取原始 token
    5) 按**脚号**对齐（同封装同脚号 = 同一块焊盘）

判定：
    SAME_SIGNAL   同脚号主信号相同  → 连线可原样保留
    NAME_ONLY     主信号相同、AF 后缀写法不同 → 可保留，仅记录
    ROLE_DIFF     电源角色不同（如 VDD vs VSS）→ 硬冲突，必须拒绝
    CONFLICT      主信号不同 → 需要重映射改线，或拒绝

注意：AF 后缀（ADC0 / USB1DP / SWCLK）只是符号里的提示，**不作为判定依据**——
      同一 GPIO 在不同型号上支持的复用功能可能不同，那属于功能核对，不是连线核对。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.eda import bridge  # noqa: E402

BODY = r"""
const A = (__CLI__.args || {});
const out = {};
for (const kw of A.keywords) {
  let d = null;
  for (let i = 0; i < 8; i++) {
    try {
      const r = await eda.lib_Device.search(kw);
      const l = Array.isArray(r) ? r : (r && r.value) || [];
      if (l.length) { d = l.find(x => x.name === kw) || l[0]; break; }
    } catch (e) {}
    await new Promise(r => setTimeout(r, 1500));
  }
  if (!d) { out[kw] = { err: 'not found' }; continue; }
  const g = await eda.lib_Symbol.getGeometry(d.symbol.uuid, d.symbol.libraryUuid);
  const pins = Array.isArray(g) ? g : (g && g.ok ? g.value : g && g.pins) || [];
  out[kw] = {
    name: d.name,
    footprint: d.footprintName,
    lcsc: d.supplierId,
    symbol: d.symbol.uuid,
    library: d.symbol.libraryUuid,
    pins: pins.map(p => ({ n: String(p.pinNumber), name: p.pinName }))
  };
}
return out;
"""

GPIO_RE = re.compile(r"^P[A-D]\d{1,2}$")
POWER_ROLES = ("VDDIO", "IOVDD", "VDDA", "VSSA", "VBAT", "VBUS", "VIN", "VDD", "VCC",
               "AGND", "DGND", "PGND", "GND", "VSS", "VEE")

# 电气等价的电源角色归一表（只归确定等价的）
ROLE_ALIAS = {"VCC": "VDD", "VBUS": "VDD", "VIN": "VDD",
              "VEE": "VSS", "GND": "VSS", "AGND": "VSS",
              "DGND": "VSS", "PGND": "VSS"}

# 同义名归一：不同厂家对同一功能用不同缩写。只收「确定等价」的，宁可少收不可错收。
SYNONYMS = {
    "NRES": "NRST", "NRST_1": "NRST", "RESET": "NRST",
    "OSCIN": "OSC_IN", "OSCOUT": "OSC_OUT",
    "TAMPER": "TAMPER_RTC", "RTC": "TAMPER_RTC",
}


def tokens(pin_name: str) -> list[str]:
    raw = re.split(r"[/\-]", pin_name or "")
    return [t.strip().upper() for t in raw if t.strip()]


def canon(pin_name: str) -> tuple[str, str]:
    """返回 (主信号, 类别)。类别 ∈ gpio / power / raw"""
    ts = tokens(pin_name)
    for t in ts:
        if GPIO_RE.match(t):
            return t, "gpio"
    ts = [SYNONYMS.get(t, t) for t in ts]
    for role in POWER_ROLES:              # 先长后短，避免 VDDA 被 VDD 吃掉
        for t in ts:
            if t == role or t.startswith(role + "_"):
                # 电气角色归一：VCC→VDD、各种 GND→VSS、VEE→VSS
                # 不归一的话「GND」和「VSS」会被判成两种角色，比对时产生假冲突
                return ROLE_ALIAS.get(role, role), "power"
    return (ts[0] if ts else ""), "raw"


# 功能角色：换芯时按**用途**对，而不是按名字对。
#
# 实测撞出来的：官方四层板 CH32V203 的晶振脚叫 `OSC_IN/PD0` / `OSC_OUT/PD1`，
# 而 GD32E230C8T6 对应的是 `PF0-OSCIN` / `PF1-OSCOUT`。
# 名字一个都对不上，但物理上就是同一件事——不按功能对，四层板一上来就被误拒。
FUNC_ROLES = {
    "OSC_IN": {"OSCIN", "XTALIN", "XIN", "XI"},
    "OSC_OUT": {"OSCOUT", "XTALOUT", "XOUT", "XO"},
    # 32.768 kHz 低速晶振是**另一件事**，不能和主晶振混为一谈。
    # GD32E230 同时有 PC14-OSC32IN 和 PF0-OSCIN，不区分就会「同功能脚有两根」而误拒。
    "OSC32_IN": {"OSC32IN", "XTAL32IN", "LSEIN"},
    "OSC32_OUT": {"OSC32OUT", "XTAL32OUT", "LSEOUT"},
    "NRST": {"NRST", "RESET", "RST", "NMI"},
    "SWDIO": {"SWDIO", "SWIO", "DIO"},
    "SWCLK": {"SWCLK", "SWCK", "CLK_SWD"},
    "BOOT0": {"BOOT0", "BOOT"},
}
_FUNC_LOOKUP = {alias: role for role, aliases in FUNC_ROLES.items() for alias in aliases}


def func_role(pin_name: str) -> str | None:
    """把一个引脚名归到「功能角色」，认不出返回 None。

    先按 token 精确查，再按「去掉分隔符后包含」兜底（`OSC_IN`/`OSCIN`/`PF0-OSCIN` 都算）。
    """
    for t in tokens(pin_name):
        key = "".join(ch for ch in t.upper() if ch.isalnum())
        if key in _FUNC_LOOKUP:
            return _FUNC_LOOKUP[key]
        if "OSC32" in key or "XTAL32" in key:
            return "OSC32_IN" if key.endswith("IN") else "OSC32_OUT"
        if key.startswith("OSC") or key.startswith("XTAL"):
            if key.endswith("IN") or key.endswith("I"):
                return "OSC_IN"
            if key.endswith("OUT") or key.endswith("O"):
                return "OSC_OUT"
    return None


def af_hint(pin_name: str) -> str:
    """非主信号的其余 token，仅作提示。"""
    ts = tokens(pin_name)
    main, kind = canon(pin_name)
    rest = []
    for t in ts:
        if t == main:
            continue
        if kind == "power" and (t == main or t.startswith(main + "_")):
            continue
        rest.append(t)
    return "/".join(rest)


def fetch(keywords: list[str]) -> dict:
    sid = bridge.open_project(_any_project())
    try:
        r = bridge.invoke(sid, BODY, args={"keywords": keywords}, timeout_ms=300_000, with_prelude=False)
        if not r.get("ok"):
            raise RuntimeError(json.dumps(r.get("error"), ensure_ascii=False)[:300])
        return r["value"]
    finally:
        bridge.close_session(sid)


def _any_project() -> str:
    """挑一个可用工程做库查询（不需要特定工程，只要有个打开的工程即可）。"""
    from src.config import projects_dir

    base = projects_dir()
    if base is None:
        raise FileNotFoundError("找不到 EDA 工程目录，请设置环境变量 REFIT_PROJECTS")
    for name in ("REFITCaseA", "BREATH555v10"):
        p = base / name / f"{name}.eprj3"
        if p.exists():
            return str(p)
    raise FileNotFoundError(f"在 {base} 下找不到 REFITCaseA 或 BREATH555v10 工程")


def compare(a: dict, b: dict) -> dict:
    pa = {p["n"]: p["name"] for p in a["pins"]}
    pb = {p["n"]: p["name"] for p in b["pins"]}
    rows = []
    for n in sorted(set(pa) | set(pb), key=lambda x: int(x) if x.isdigit() else 999):
        na, nb = pa.get(n), pb.get(n)
        if na is None or nb is None:
            rows.append({"pin": n, "a": na, "b": nb, "verdict": "MISSING",
                         "a_main": canon(na or "")[0], "b_main": canon(nb or "")[0]})
            continue
        ma, ka = canon(na)
        mb, kb = canon(nb)
        if ma != mb:
            verdict = "ROLE_DIFF" if (ka == "power" and kb == "power") else "CONFLICT"
        elif af_hint(na) != af_hint(nb):
            verdict = "NAME_ONLY"
        else:
            verdict = "SAME_SIGNAL"
        rows.append({"pin": n, "a": na, "b": nb, "a_main": ma, "b_main": mb,
                     "a_af": af_hint(na), "b_af": af_hint(nb), "verdict": verdict})
    from src.decide import footprint as fp_mod
    same_fp = fp_mod.same(a["footprint"], b["footprint"])
    return {
        "a": {"name": a["name"], "footprint": a["footprint"], "lcsc": a["lcsc"]},
        "b": {"name": b["name"], "footprint": b["footprint"], "lcsc": b["lcsc"]},
        "footprint_same": same_fp,
        "pin_count": {"a": len(pa), "b": len(pb)},
        # 第一道闸：封装不同 → 直接拒绝，不做逐脚比对（换封装等于换板，超出 Refit 范围）
        "refused": (not same_fp) or len(pa) != len(pb),
        "refuse_reason": ("封装不同：" + fp_mod.describe(a["footprint"], b["footprint"])) if not same_fp
                         else ("引脚数不同：%d vs %d" % (len(pa), len(pb)) if len(pa) != len(pb) else ""),
        "rows": rows,
    }


def report(res: dict, verbose: bool = False) -> list[str]:
    from collections import Counter

    rows = res["rows"]
    cnt = Counter(r["verdict"] for r in rows)
    out = []
    a, b = res["a"], res["b"]
    out.append(f"{a['name']}  {a['footprint']}  {a['lcsc']}")
    out.append(f"{b['name']}  {b['footprint']}  {b['lcsc']}")
    out.append(f"封装一致：{'是' if res['footprint_same'] else '否'}　"
               f"引脚数 {res['pin_count']['a']} / {res['pin_count']['b']}")
    out.append("")
    if res.get("refused"):
        out.append("判定：REFUSE　拒绝执行")
        out.append(f"    理由：{res.get('refuse_reason')}")
        out.append("    换封装等于换板（板框、焊盘、装配全部要改），超出 Refit 的改版范围。")
        out.append("    按设计原则，硬冲突必须拒绝执行，不做「尽力而为」的硬改。")
        return out

    out.append("判定分布：" + "　".join(f"{k} {v}" for k, v in sorted(cnt.items())))

    bad = [r for r in rows if r["verdict"] in ("CONFLICT", "ROLE_DIFF", "MISSING")]
    if bad:
        out.append("")
        out.append("需要处理的引脚：")
        for r in bad:
            out.append(f"    脚{r['pin']:<3} {r['verdict']:<10} {r['a'] or '-'}  →  {r['b'] or '-'}")

    name_only = [r for r in rows if r["verdict"] == "NAME_ONLY"]
    if name_only and verbose:
        out.append("")
        out.append("仅命名不同（主信号一致，可保留）：")
        for r in name_only:
            out.append(f"    脚{r['pin']:<3} {r['a']:<22} → {r['b']:<22}  AF: {r['a_af']} / {r['b_af']}")

    out.append("")
    out.append(f"结论：{len(rows) - len(bad)}/{len(rows)} 脚主信号一致，"
               f"{len(bad)} 脚需处理")
    return out


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="两型号引脚功能比对")
    ap.add_argument("--from", dest="src", default="CH32V203C8T6")
    ap.add_argument("--to", dest="dst", default="GD32F303CCT6")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)

    got = fetch([a.src, a.dst])
    for k, v in got.items():
        if isinstance(v, dict) and v.get("err"):
            raise SystemExit(f"{k}: {v['err']}")
    res = compare(got[a.src], got[a.dst])
    print("\n".join(report(res, a.verbose)))
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写出 {a.json_out}")
    if res.get("refused"):
        return 2
    bad = [r for r in res["rows"] if r["verdict"] in ("CONFLICT", "ROLE_DIFF", "MISSING")]
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
