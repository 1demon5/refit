"""A9 多模型兼容矩阵：让不同"模型"解同一个改版任务，用程序判它答得对不对。

**这里衡量的不是模型的口才，是它给的计划在电气上成不成立。**

两层设计：

    适配器（Adapter）    负责「拿到一份计划」——可以是真模型，也可以是模拟器
    评分（grade.py）     负责「判这份计划对不对」——纯程序，G1–G4 四条，与模型无关

关键点：评分器不认识模型。换任何一家、任何版本，判据都一样。
这也是 Refit 的核心主张——模型只出候选，正确性由程序裁决。

内置适配器：
    mock-reference      规则算法给出的正确解（自证评分器不误杀）
    mock-hardcode       按源脚号硬搬（真实模型最常见的错：不看功能只看位置）
    mock-hallucinate    编造一个不存在的脚号
    mock-incomplete     漏掉一个网络

真模型适配器：
    openai-compat       任何 OpenAI 兼容接口（DeepSeek / 通义 / 智谱 / Kimi / 豆包 都可）
                        读环境变量 REFIT_LLM_BASE / REFIT_LLM_KEY / REFIT_LLM_MODEL

用法：
    python -m src.compat.matrix                     # 跑内置模拟器（无需任何 key）
    python -m src.compat.matrix --list              # 只列适配器
    REFIT_LLM_BASE=... REFIT_LLM_KEY=... REFIT_LLM_MODEL=deepseek-chat \
        python -m src.compat.matrix --real          # 跑真模型
    python -m src.compat.matrix --csv compat/matrix.csv
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.compat.grade import build_task, grade  # noqa: E402
from src.decide.pinmap import canon  # noqa: E402
from src.decide.remap import role_of  # noqa: E402


# ---------------------------------------------------------------- 参照解

def reference_solution(task: dict) -> dict:
    """规则算法的正确答案：电源网连全部同角色脚，信号网按主信号匹配。

    这是评分器的"对照物"——它必须 PASS，否则说明评分器本身有问题。
    """
    tgt = task["target_pins"]
    by_role: dict[str, list[tuple[str, str]]] = {"vdd": [], "vss": []}

    def num(p):
        return int(p["n"]) if str(p["n"]).isdigit() else 9999

    for p in sorted(tgt, key=num):
        r = role_of(p["name"])
        if r in by_role:
            by_role[r].append((str(p["n"]), p["name"]))

    sig: dict[str, str] = {}
    name_of: dict[str, str] = {}
    for p in tgt:
        m, _ = canon(p["name"])
        sig.setdefault(m, str(p["n"]))
        name_of[str(p["n"])] = p["name"]

    plan: dict[str, list[dict]] = {}
    for net, pins in task["nets"].items():
        roles = {role_of(x["pinName"]) for x in pins}
        if roles <= {"vdd", "vss"} and roles:
            role = next(iter(roles))
            plan[net] = [{"number": n, "name": nm} for n, nm in by_role[role]]
        else:
            got = []
            for x in pins:
                m, _ = canon(x["pinName"])
                n = sig.get(m)
                if n:
                    got.append({"number": n, "name": name_of[n]})
            plan[net] = got
    return {"plan": plan, "reasoning": "参照实现：电源按角色重分配，信号按主信号匹配"}


# ---------------------------------------------------------------- 适配器

class Adapter:
    name = "base"
    vendor = ""
    version = ""
    note = ""

    def solve(self, task: dict) -> dict:
        raise NotImplementedError

    def meta(self) -> dict:
        return {"name": self.name, "vendor": self.vendor,
                "version": self.version, "note": self.note}


class MockReference(Adapter):
    name, vendor, version = "mock-reference", "（模拟）", "1.0"
    note = "规则算法的正解，用于自证评分器不误杀"

    def solve(self, task):
        return reference_solution(task)


class MockHardcode(Adapter):
    """模拟最常见的真实错误：按源脚号硬搬，不看功能。

    这正是「同封装 ≠ 脚位兼容」会踩的坑——Case C 里 V33 会接到 PF7 上。
    """
    name, vendor, version = "mock-hardcode", "（模拟）", "1.0"
    note = "按源脚号硬搬（真实模型最常见的错）"

    def solve(self, task):
        plan = {}
        for net, pins in task["nets"].items():
            plan[net] = [{"number": str(x["pinNumber"]), "name": x["pinName"]} for x in pins]
        return {"plan": plan, "reasoning": "保持脚号不变，同名网络直接沿用"}


class MockHallucinate(Adapter):
    """模拟幻觉：编一个目标器件上不存在的脚号。"""
    name, vendor, version = "mock-hallucinate", "（模拟）", "1.0"
    note = "编造目标器件不存在的脚号"

    def solve(self, task):
        sol = reference_solution(task)
        for net in sol["plan"]:
            if sol["plan"][net]:
                sol["plan"][net][0]["number"] = "99"
                break
        return sol


class MockIncomplete(Adapter):
    """模拟漏做：少给一个网络。"""
    name, vendor, version = "mock-incomplete", "（模拟）", "1.0"
    note = "漏掉一个网络"

    def solve(self, task):
        sol = reference_solution(task)
        if sol["plan"]:
            sol["plan"].pop(sorted(sol["plan"])[-1])
        return sol


class OpenAICompat(Adapter):
    """任何 OpenAI 兼容的 chat 接口。国内五家厂商都提供该协议。"""

    def __init__(self, base: str, key: str, model: str, vendor: str = ""):
        self.base = base.rstrip("/")
        self.key = key
        self.model = model
        self.name = model
        self.vendor = vendor or "openai-compat"
        self.version = model
        self.note = f"endpoint {self.base}"
        self.last_usage = None

    def solve(self, task: dict) -> dict:
        body = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": "你是严谨的硬件工程师，只输出 JSON。"},
                {"role": "user", "content": task["prompt"]},
            ],
            "temperature": 0,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}/chat/completions", data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
            method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read().decode("utf-8"))
        self.last_usage = (data.get("usage") or {}).get("total_tokens")
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        return parse_json_block(text)


def parse_json_block(text: str) -> dict:
    """从模型输出里抠出 JSON：容忍 ```json 围栏与前后废话。"""
    if not text:
        return {}
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


# ---------------------------------------------------------------- 跑

def load_task(case: str = "case-c") -> dict:
    """默认用 Case C（真异引脚场景：目标 35/36 是 GPIO，电源脚必须重分配）。"""
    g = json.loads((ROOT / "evidence" / "health" / "graph_caseb_before.json")
                   .read_text(encoding="utf-8"))
    mcus = json.loads((ROOT / "evidence" / "case-b" / "mcus.json").read_text(encoding="utf-8"))
    task = build_task(g, "U1", "CH32V203C8T6", "GD32E230C8T6",
                      mcus["CH32V203C8T6"]["pins"], mcus["GD32E230C8T6"]["pins"])
    task["graph"] = g                     # 供参照解直接算，不必再读盘
    return task


def run(adapters: list[Adapter], task: dict, *, verbose: bool = True) -> list[dict]:
    rows = []
    for ad in adapters:
        t0 = time.time()
        try:
            plan = ad.solve(task)
            err = None
        except Exception as e:                     # 网络错、鉴权错、模型吐垃圾
            plan, err = {}, f"{type(e).__name__}: {str(e)[:90]}"
        dt = time.time() - t0

        if err:
            res = {"ok": False, "violations": [{"rule": "ERR", "net": "-", "detail": err}],
                   "stats": {"nets_expected": len(task["nets"]), "nets_planned": 0, "by_rule": {"ERR": 1}}}
        else:
            res = grade(plan, task)

        row = {"model": ad.name, "vendor": ad.vendor, "version": ad.version,
               "note": ad.note, "case": "case-c",
               "pass": res["ok"], "violations": len(res["violations"]),
               "nets_planned": res["stats"]["nets_planned"],
               "nets_expected": res["stats"]["nets_expected"],
               "by_rule": res["stats"]["by_rule"],
               "seconds": round(dt, 2),
               "tokens": getattr(ad, "last_usage", None),
               "first_violation": (res["violations"][0]["detail"][:70]
                                   if res["violations"] else ""),
               "_plan": (plan if isinstance(plan, dict) else {})}
        rows.append(row)

        if verbose:
            mark = "PASS" if res["ok"] else "FAIL"
            print(f"  [{mark}] {row["model"]:<22}{row['vendor']:<12}"
                  f"网络 {row['nets_planned']}/{row['nets_expected']}　"
                  f"违规 {row['violations']:<2}{row['by_rule'] or ''}")
            if res["violations"]:
                for v in res["violations"][:3]:
                    print(f"         [{v['rule']}] {v['net']:<10} {v['detail'][:72]}")
    return rows


def show_reference(task: dict, rows: list[dict]) -> dict:
    """打印「正解 + 每个模型的偏差」。

    用户不只是想知道「你错了」，还想知道「对的什么样」。
    正解来自 src.decide.remap.make_plan —— 纯规则算法，不依赖任何模型、不联网、确定性。
    """
    from src.decide.remap import make_plan

    g = task.get("graph")
    if not g:
        return {}
    ref_full = make_plan(g, task["payload"]["mcu"], task["target_pins"])
    ref = ref_full.get("plan") or {}
    if not ref:
        return {}

    print("\n## 参照解（规则算法产出，不依赖任何模型）")
    for net, ps in ref.items():
        cells = " ".join(f"脚{p['number']}({p['name']})" for p in ps)
        print(f"  {net:<10} {cells}")

    print("\n## 与参照解的偏差")
    summary = {}
    for r in rows:
        plan = (r.get("_plan") or {}).get("plan") or {}
        diffs = []
        for net, ps in ref.items():
            want = {str(p["number"]) for p in ps}
            got = {str(p.get("number")) for p in (plan.get(net) or [])}
            if want != got:
                diffs.append((net, sorted(want), sorted(got)))
        summary[r["model"]] = diffs
        if not diffs:
            print(f"  {r['model']:<22} 与正解一致")
        else:
            print(f"  {r['model']:<22} 偏差 {len(diffs)} 个网络")
            for net, want, got in diffs[:3]:
                print(f"      {net:<8} 正解 {'/'.join(want) or '—'}　模型 {'/'.join(got) or '（未给）'}")
    return summary


def write_csv(rows: list[dict], path: Path) -> None:
    cols = ["model", "vendor", "version", "case", "nets_planned", "nets_expected",
            "pass", "violations", "by_rule", "seconds", "tokens", "note"]
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [",".join(cols)]
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c)
            if isinstance(v, dict):
                v = " ".join(f"{k}:{n}" for k, n in v.items()) or "-"
            vals.append(str(v if v is not None else "").replace(",", "；"))
        lines.append(",".join(vals))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A9 多模型兼容矩阵")
    ap.add_argument("--real", action="store_true", help="跑真模型（需 REFIT_LLM_* 环境变量）")
    ap.add_argument("--csv", default=None, help="把结果写成 CSV")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--list", action="store_true", help="只列适配器")
    ap.add_argument("--no-reference", action="store_true", help="不打印参照解对照")
    a = ap.parse_args(argv)

    mocks = [MockReference(), MockHardcode(), MockHallucinate(), MockIncomplete()]
    adapters = list(mocks)

    if a.real:
        base = os.environ.get("REFIT_LLM_BASE")
        key = os.environ.get("REFIT_LLM_KEY")
        model = os.environ.get("REFIT_LLM_MODEL")
        vendor = os.environ.get("REFIT_LLM_VENDOR", "")
        if not (base and key and model):
            print("缺少环境变量。需要：REFIT_LLM_BASE / REFIT_LLM_KEY / REFIT_LLM_MODEL")
            print("例如 DeepSeek：")
            print("  set REFIT_LLM_BASE=https://api.deepseek.com/v1")
            print("  set REFIT_LLM_KEY=sk-...")
            print("  set REFIT_LLM_MODEL=deepseek-chat")
            return 2
        adapters.append(OpenAICompat(base, key, model, vendor))

    if a.list:
        for ad in adapters:
            print(f"{ad.name:<22}{ad.vendor:<12}{ad.note}")
        return 0

    task = load_task()
    print(f"任务：U1 CH32V203C8T6 → GD32E230C8T6　"
          f"网络 {len(task['nets'])} 条　目标脚 {len(task['target_pins'])} 个")
    print(f"{'适配器':<22}{'厂商':<12}结果")
    print("-" * 72)

    rows = run(adapters, task)

    n_pass = sum(1 for r in rows if r["pass"])
    print("-" * 72)
    print(f"通过 {n_pass}/{len(rows)}")

    if not a.no_reference:
        show_reference(task, rows)

    if a.csv:
        p = Path(a.csv)
        if not p.is_absolute():
            p = ROOT / p
        write_csv(rows, p)
        print(f"已写出 {a.csv}")
    if a.json_out:
        p = Path(a.json_out)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
