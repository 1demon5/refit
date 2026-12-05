"""原理图 DRC 执行与分类。

关键点：`sch_Drc.check` 是**画布接口**，headless 会话里必须先 openDocument + waitForDocumentReady
才能跑，否则报 doctype(0) not support。运行时命名空间是小写 `eda.sch_Drc`。

DRC 的 `type` 需要按「电气错误 / 外观警告」分开看：
    - 错误类（ERROR）：悬空引脚、网络名冲突、对象越界……  → 必须归零
    - 警告类（WARNING）：不在格点、物料属性未同步……      → 可接受，需登记
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.eda import bridge  # noqa: E402

BODY = r"""
const A = (__CLI__.args || {});
const info = await (async () => {
  for (let i = 0; i < 30; i++) {
    try { const x = await eda.dmt_Project.getCurrentProjectInfo(); if (x && x.uuid) return x; } catch (e) {}
    await new Promise(r => setTimeout(r, 1000));
  }
  return null;
})();
if (!info) throw new Error('会话中没有打开的工程');

let pages = [];
for (let i = 0; i < 30; i++) {
  const r = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  pages = Array.isArray(r) ? r : (r && r.value) || [];
  if (pages.length) break;
  await new Promise(r => setTimeout(r, 1000));
}

const perPage = [];
const all = [];
for (const pg of pages) {
  try {
    await eda.dmt_EditorControl.openDocument(pg.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000);
    try { await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }); } catch (e) {}
    const r = await eda.sch_Drc.check(false, false, true);
    const arr = Array.isArray(r) ? r : [];
    perPage.push({ page: pg.name, count: arr.length });
    for (const it of arr) {
      all.push({
        page: pg.name,
        type: it.type,
        rule: it.rule,
        message: (it.message || '').slice(0, 120),
        primitives: (it.primitives || []).map(p => (p.designator || p.name || '?')).slice(0, 6)
      });
    }
  } catch (e) {
    perPage.push({ page: pg.name, err: String(e && e.message || e).slice(0, 100) });
  }
}
return { project: info.friendlyName, pages: perPage, items: all };
"""


def fetch_drc(project: str | Path) -> dict:
    sid = bridge.open_project(str(project))
    try:
        r = bridge.invoke(sid, BODY, timeout_ms=600_000)
        if not r.get("ok"):
            raise RuntimeError(json.dumps(r.get("error"), ensure_ascii=False)[:300])
        return r["value"]
    finally:
        bridge.close_session(sid)


def dedupe(items: list[dict]) -> list[dict]:
    """EDA 会把整份原理图的检查结果按图页重复返回（同一条在每个页各出现一次），
    这里按 (type, rule, primitives) 去重，只保留唯一问题。"""
    seen, out = set(), []
    for i in items:
        key = (i["type"], i["rule"], tuple(i["primitives"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out


def classify(res: dict) -> dict:
    items = dedupe(res["items"])
    by_type = Counter(i["type"] for i in items)
    by_pair = Counter(f"{i['type']}/{i['rule']}" for i in items)
    # EDA 的 type 命名：ERROR / WARNING / INFO（大小写以实测为准）
    errors = [i for i in items if str(i["type"]).upper().startswith("ERROR")]
    warns = [i for i in items if str(i["type"]).upper().startswith("WARN")]
    other = [i for i in items if i not in errors and i not in warns]
    return {
        "total": len(items),
        "errors": errors,
        "warnings": warns,
        "other": other,
        "by_type": dict(by_type),
        "by_pair": dict(by_pair),
    }


def report(res: dict, c: dict) -> list[str]:
    lines = [f"工程 {res['project']}　图页：" + "、".join(
        f"{p['page']}({p.get('count', p.get('err'))})" for p in res["pages"])]
    lines.append(f"DRC 条目合计 {c['total']}　错误 {len(c['errors'])}　警告 {len(c['warnings'])}")
    if c["by_pair"]:
        lines.append("规则分布：")
        for k, v in sorted(c["by_pair"].items(), key=lambda kv: -kv[1]):
            lines.append(f"    {k:<40} {v}")
    if c["errors"]:
        lines.append("错误明细：")
        for e in c["errors"][:20]:
            lines.append(f"    [{e['page']}] {e['rule']} {e['primitives']} {e['message']}")
    return lines


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="原理图 DRC（分页、分类）")
    ap.add_argument("project")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    res = fetch_drc(a.project)
    c = classify(res)
    print("\n".join(report(res, c)))
    if a.json_out:
        Path(a.json_out).write_text(
            json.dumps({"raw": res, "summary": {k: (v if not isinstance(v, list) else len(v))
                                                for k, v in c.items()}},
                       ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if c["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
