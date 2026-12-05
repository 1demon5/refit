"""体检层评测：在 12 个注入缺陷上算检出率，在 3 块正常板上算误报。

判定口径（二值，可复核）：
    - 检出：该缺陷变体上，出现了「期望规则 + 期望器件」的条目
    - 误报：正常板上出现的 error 级条目（warn 不计，因为正常板上的 INPUT_PROTECTION
            是真实缺失，不是误报；它的存在与数量单独列出）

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


def run_graph(graph: dict) -> dict:
    rails = infer_rails(list(graph["nets"]))
    return inspect(graph, rails)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defects", default="evidence/health/defects")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    ddir = Path(a.defects)
    manifest = json.loads((ddir / "manifest.json").read_text(encoding="utf-8"))

    rows = []
    hit = 0
    for m in manifest:
        nl = json.loads(Path(m["file"]).read_text(encoding="utf-8"))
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

    print(f"注入缺陷集：{total} 个　　检出 {hit} 个　　检出率 {rate:.1f}%")
    print()
    print(f"{'ID':<5}{'期望规则':<26}{'器件':<6}{'结果':<6}说明")
    for r in rows:
        print(f"{r['id']:<5}{r['expect_rule']:<26}{r['target']:<6}"
              f"{'✅' if r['detected'] else '❌':<6}{r['got']}")

    print()
    print("正常板误报（只算 error 级）：")
    falses = 0
    clean_rows = []
    for label, path in CLEAN:
        p = Path(path)
        if not p.exists():
            print(f"  {label:<26} 图不存在，跳过")
            continue
        res = run_graph(json.loads(p.read_text(encoding="utf-8")))
        s = res["summary"]
        es = [f for f in res["findings"] if f["severity"] == "error"]
        falses += len(es)
        clean_rows.append({"board": label, "error": s["error"], "warn": s["warn"],
                           "by_rule": s["by_rule"]})
        print(f"  {label:<26} error {s['error']}　warn {s['warn']}　{s['by_rule'] or ''}")
        for f in es:
            print(f"      ! {f['rule']} {f['ref']} {f['detail']}")

    print()
    print("=" * 56)
    ok_rate = rate >= 90.0
    ok_fp = falses <= 1
    print(f"检出率　　 {rate:.1f}%  （目标 ≥90%）　{'PASS' if ok_rate else 'FAIL'}")
    print(f"误报数　　 {falses} 项 error（目标 ≤1 项/工程）　{'PASS' if ok_fp else 'FAIL'}")
    print(f"总判定　　 {'PASS' if ok_rate and ok_fp else 'FAIL'}")

    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps({
            "total": total, "hit": hit, "rate": rate,
            "rows": rows, "clean": clean_rows, "false_errors": falses,
            "pass": ok_rate and ok_fp,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写出 {a.json_out}")

    return 0 if (ok_rate and ok_fp) else 1


if __name__ == "__main__":
    raise SystemExit(main())
