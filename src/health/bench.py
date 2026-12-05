"""体检层评测：在 12 个注入缺陷上算检出率，在 3 块正常板上算误报。

判定口径（二值，可复核）：
    - 检出：该缺陷变体上，出现了「期望规则 + 期望器件」的条目
    - 误报：正常板上出现的 error 级条目（warn 不计，因为正常板上的 INPUT_PROTECTION
            是真实缺失，不是误报；它的存在与数量单独列出）

所有路径以仓库根为基准，不依赖当前工作目录。

用法：
    python -m src.health.bench
    python -m src.health.bench --json-out evidence/health/bench.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.health.inspect import infer_rails, inspect  # noqa: E402
from src.ingest.build_graph import build_graph  # noqa: E402

CLEAN = [
    ("555 呼吸灯板（37 器件）", "evidence/health/graph_clean.json"),
    ("Case A 换芯后（37 器件）", "evidence/health/graph_casea.json"),
    ("Case B 换主控后（11 器件）", "evidence/health/graph_caseb.json"),
]

RATE_TARGET = 90.0      # 检出率下限（%）
FP_TARGET = 1           # 每块正常板允许的 error 级误报数


def run_graph(graph: dict) -> dict:
    rails = infer_rails(list(graph["nets"]))
    return inspect(graph, rails)


def evaluate(ddir: Path | None = None) -> dict:
    """跑缺陷集与正常板，返回结构化结果。供 bench CLI 与 src.demo 共用。"""
    ddir = ddir or (ROOT / "evidence" / "health" / "defects")
    manifest = json.loads((ddir / "manifest.json").read_text(encoding="utf-8"))

    rows = []
    hit = 0
    for m in manifest:
        # manifest 里记的是相对路径（相对仓库根），不能依赖 cwd
        f = Path(m["file"])
        if not f.is_absolute():
            f = ROOT / f
        nl = json.loads(f.read_text(encoding="utf-8"))
        try:
            g = build_graph(nl)
        except Exception as e:                      # 注入导致图不合法也记为未检出
            rows.append({**m, "detected": False, "got": f"build-error {e}"})
            continue
        res = run_graph(g)
        got = [f for f in res["findings"] if f["rule"] == m["expect_rule"]]
        same_ref = [f for f in got if f["ref"] == m["target"] or m["target"] in f["detail"]]
        ok = bool(same_ref)
        hit += ok
        rows.append({**m, "detected": ok,
                     "got": "; ".join(f"{f['rule']}@{f['ref']}" for f in same_ref) or
                            ("规则触发但器件不符: " + "; ".join(f"{f['rule']}@{f['ref']}" for f in got)
                             if got else "无相关条目")})

    total = len(rows)
    rate = hit / total * 100 if total else 0.0

    clean_rows = []
    falses = 0
    for label, rel in CLEAN:
        p = ROOT / rel
        if not p.exists():
            clean_rows.append({"board": label, "error": None, "warn": None,
                               "by_rule": {}, "note": "图不存在"})
            continue
        res = run_graph(json.loads(p.read_text(encoding="utf-8")))
        s = res["summary"]
        es = [f for f in res["findings"] if f["severity"] == "error"]
        falses += len(es)
        clean_rows.append({"board": label, "error": s["error"], "warn": s["warn"],
                           "by_rule": s["by_rule"], "errors": es})

    ok_rate = rate >= RATE_TARGET
    ok_fp = falses <= FP_TARGET
    return {
        "total": total, "hit": hit, "rate": rate, "rows": rows,
        "clean": [{k: v for k, v in c.items() if k != "errors"} for c in clean_rows],
        "false_errors": falses,
        "targets": {"rate_min": RATE_TARGET, "false_positive_max": FP_TARGET},
        "pass_rate": ok_rate, "pass_fp": ok_fp,
        "pass": ok_rate and ok_fp,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defects", default=None, help="缺陷集目录（默认 evidence/health/defects）")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    r = evaluate(Path(a.defects) if a.defects else None)
    rows, total, hit, rate = r["rows"], r["total"], r["hit"], r["rate"]

    print(f"注入缺陷集：{total} 个　　检出 {hit} 个　　检出率 {rate:.1f}%")
    print()
    print(f"{'ID':<5}{'期望规则':<26}{'器件':<6}{'结果':<6}说明")
    for x in rows:
        print(f"{x['id']:<5}{x['expect_rule']:<26}{x['target']:<6}"
              f"{'✅' if x['detected'] else '❌':<6}{x['got']}")

    print()
    print("正常板误报（只算 error 级）：")
    for c in r["clean"]:
        if c.get("note"):
            print(f"  {c['board']:<26} {c['note']}，跳过")
            continue
        print(f"  {c['board']:<26} error {c['error']}　warn {c['warn']}　{c['by_rule'] or ''}")

    print()
    print("=" * 56)
    print(f"检出率　　 {rate:.1f}%  （目标 ≥{RATE_TARGET:.0f}%）　{'PASS' if r['pass_rate'] else 'FAIL'}")
    print(f"误报数　　 {r['false_errors']} 项 error（目标 ≤{FP_TARGET} 项/工程）　"
          f"{'PASS' if r['pass_fp'] else 'FAIL'}")
    print(f"总判定　　 {'PASS' if r['pass'] else 'FAIL'}")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写出 {a.json_out}")

    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
