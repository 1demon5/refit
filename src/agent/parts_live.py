"""从 EDA 器件库取「型号 → 引脚表」，缓存到本地。

为什么需要：内置库只有 9 颗 48 脚 MCU，真实改版要换的料远不止这些。
取一次、缓存一次，之后离线也能算。

铁律：**取不到就报取不到，绝不编一份引脚表出来。**
引脚表错一位，整块板的网络就连错，而 DRC 不查这个。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "runs" / "parts-cache.json"
JS = Path(__file__).with_name("parts.js")


def load_cache() -> dict:
    if not CACHE.exists():
        return {}
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def save_cache(parts: list[dict]) -> Path:
    db = load_cache()
    for p in parts:
        key = (p.get("name") or "").strip().upper()
        if not key or not p.get("pins"):
            continue
        db[key] = {
            "name": p["name"],
            "footprint": p.get("footprint", ""),
            "lcsc": p.get("lcsc", ""),
            "pins": [{"n": str(x["n"]), "name": x.get("name", "")} for x in p["pins"]],
            "source": "eda-live",
        }
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")
    return CACHE


def fetch(*, keyword: str | None = None, lcsc: str | None = None,
          project: str | None = None, limit: int = 5,
          timeout_ms: int = 240_000) -> dict:
    """调 EDA 器件库。连不上就抛，不做任何降级伪造。"""
    from src.eda import bridge

    if not keyword and not lcsc:
        raise ValueError("keyword 与 lcsc 至少给一个")

    session = None
    try:
        session = bridge.open_project(project or _any_project())
        body = JS.read_text(encoding="utf-8")
        res = bridge.invoke(session, body,
                            args={"keyword": keyword or "", "lcsc": lcsc or "", "limit": limit},
                            timeout_ms=timeout_ms, with_prelude=False)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            f"连不上 EDA 客户端，取不到引脚表：{e}\n"
            "先 `lceda-pro doctor` 确认 connected:true（客户端要开着），"
            "或用 --pins-file 直接给引脚表。"
        ) from e
    finally:
        if session:
            try:
                bridge.close_session(session)
            except Exception:  # noqa: BLE001
                pass

    if not res.get("ok"):
        raise RuntimeError(f"器件库调用失败：{json.dumps(res.get('error'), ensure_ascii=False)[:300]}")
    v = res.get("value") or {}
    parts = v.get("parts") or []
    if not parts:
        raise RuntimeError(v.get("note") or "器件库里没取到引脚表")
    return {"parts": parts, "debug": v.get("debug") or []}


def _eprj_of(p: str | Path) -> str:
    """EDA 的 open 要的是 .eprj3 文件，不是目录。"""
    q = Path(p)
    if q.is_file():
        return str(q)
    for f in sorted(q.glob("*.eprj3")) or sorted(q.glob("*.eprj")):
        return str(f)
    raise FileNotFoundError(f"{q} 里没有 .eprj3 文件")


def _any_project() -> str:
    from src import config
    base = config.projects_dir()
    if base is None:
        raise FileNotFoundError("工程目录未配置（设 REFIT_PROJECTS）")
    for name in ("REFITCaseB0", "REFITCaseA", "BREATH555v10"):
        p = base / name
        if p.exists():
            return _eprj_of(p)
    for p in sorted(base.iterdir()):
        if p.is_dir():
            return _eprj_of(p)
    raise FileNotFoundError(f"{base} 下没有工程")


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="从 EDA 器件库补充型号引脚表")
    ap.add_argument("--keyword", default=None, help="型号关键词，如 TP4056")
    ap.add_argument("--lcsc", default=None, help="立创编号，如 C12345")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--project", default=None, help="用来开会话的工程目录")
    ap.add_argument("--list", action="store_true", help="列出缓存里已有的型号")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args(argv)

    if a.list:
        db = load_cache()
        print(f"缓存 {len(db)} 个型号：{CACHE}")
        for k in sorted(db):
            v = db[k]
            print(f"  {v['name']:<20}{v['footprint']:<40}{v['lcsc']:<12}{len(v['pins'])} 脚")
        return 0

    try:
        r = fetch(keyword=a.keyword, lcsc=a.lcsc, project=a.project, limit=a.limit)
    except (RuntimeError, ValueError) as e:
        print(f"失败：{e}")
        return 2

    for p in r["parts"]:
        print(f"{p['name']}　{p['footprint']}　{p['lcsc']}　{p['pinCount']} 脚")
        print("  " + " ".join(f"{x['n']}:{x['name']}" for x in p["pins"][:12])
              + (" …" if p["pinCount"] > 12 else ""))
    if not a.no_save:
        print(f"\n已写入缓存 {save_cache(r['parts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
