"""本机工程索引：把本机已有工程里用过的器件，变成可换型的候选。

为什么需要：内置库只有几十颗，真实改版要换的料多半不在里面。
但工程师机器上的工程文件里本来就带着「型号 → 引脚名」——同一颗料在别的板上用过，
那份引脚表就是可信的。扫一次、缓存一次，库越用越全，而且不需要联网。

铁律：**只从工程文件里如实提取，一个脚名都不猜。**
下面几种情况一律不收，宁可库里没有：
- 脚号重复（符号画错了，提取出来必然错位）
- 脚名全空，或脚名就是脚号（说明这个符号没填引脚名，拿不到功能信息）
- 同一型号在两块板上引脚名不一致（有人改过符号，或型号归一化错了）

和 parts_live 的区别：那边是向 EDA 器件库「取」，需要客户端；这边是读本机文件，
离线可跑。两者都只做提取，不做推断。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from src.ingest.esch import _name_of, _ref_lcsc, _ref_model, parse_sheet

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "runs" / "local-index.json"

# 遍历时直接跳过的目录名：工程不会在这些里面，进去纯浪费时间
SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
    "env", ".tmp", "temp", "build", "dist", "target", "out",
    "$RECYCLE.BIN", "System Volume Information", "Windows", "Program Files",
    "Program Files (x86)", "AppData", "Library", "Applications",
}
MAX_SHEETS = 120      # 单个工程最多读多少页原理图
MAX_DEPTH = 4         # 从根目录往下最多钻几层
MIN_PINS = 4          # 少于 4 脚的（电阻电容二极管）对换型没意义
DES_RE = re.compile(r"^[A-Za-z]{1,3}\d+$")


def _norm(s: str) -> str:
    return "".join(str(s).split()).upper()


# ---------------------------------------------------------------- 找工程

def find_projects(root: str | Path, max_depth: int = MAX_DEPTH) -> list[Path]:
    """在 root 下找 LCEDA 工程。

    两种形态都认：
    - `xxx.eprj3` 文件（单文件工程）
    - 含 `sch/*/*.esch2` 的文件夹（文件夹工程）
    找到文件夹工程后不再往下钻，避免把它的子目录重复当成工程。
    """
    p = Path(root)
    if p.is_file():
        return [p] if p.suffix.lower() == ".eprj3" else []
    if not p.is_dir():
        return []

    found: list[Path] = []
    base_depth = len(p.resolve().parts)
    stack: list[Path] = [p]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue

        has_sch = any(e.name == "sch" and e.is_dir() for e in entries
                      if not e.is_symlink())
        if has_sch:
            try:
                if any((d / "sch").glob("*/*.esch2")):
                    found.append(d)
                    continue          # 是工程，别再往下当目录树翻
            except OSError:
                pass

        for e in entries:
            try:
                if e.is_symlink():
                    continue
                if e.is_file() and e.name.lower().endswith(".eprj3"):
                    found.append(Path(e.path))
                elif e.is_dir():
                    if e.name in SKIP_DIRS or e.name.startswith("."):
                        continue
                    if len(Path(e.path).resolve().parts) - base_depth >= max_depth:
                        continue
                    stack.append(Path(e.path))
            except OSError:
                continue
    return sorted(set(found))


# ---------------------------------------------------------------- 抽引脚表

def _pins_of(tmpl: list[dict]) -> list[dict]:
    return [{"n": str(p["number"]), "name": str(p.get("name") or "").strip()}
            for p in tmpl if str(p.get("number") or "").strip()]


def _usable(pins: list[dict]) -> str:
    """能不能当引脚表用。返回空串 = 能用，否则返回拒收理由。"""
    if len(pins) < MIN_PINS:
        return f"脚数太少（{len(pins)} < {MIN_PINS}）"
    nums = [p["n"] for p in pins]
    if len(set(nums)) != len(nums):
        dup = sorted({n for n in nums if nums.count(n) > 1})
        return f"脚号重复（{','.join(dup[:5])}）"
    named = [p for p in pins if p["name"] and p["name"] != p["n"]]
    need = max(3, len(pins) // 2)
    if len(named) < need:
        return f"脚名不全（{len(named)}/{len(pins)} 个有名字）"
    return ""


def extract_project(eprj: str | Path, rejected: dict | None = None) -> dict:
    """读一个工程，返回 {型号: 条目}。条目里的 pins 就是该工程的符号引脚表。

    `rejected` 传进来一个 dict 就顺手把「为什么某颗料没收」记进去 ——
    用户看到「库里没有」时，该知道是没扫到、还是扫到了但不能用。
    """
    eprj = Path(eprj)
    base = eprj.parent if eprj.is_file() else eprj
    sheets = sorted(base.glob("sch/*/*.esch2"))[:MAX_SHEETS]
    if not sheets:
        sheets = sorted(base.glob("**/*.esch2"))[:MAX_SHEETS]
    if not sheets:
        return {}

    out: dict[str, dict] = {}
    local_skipped: dict[str, str] = {}
    for sp in sheets:
        try:
            sh = parse_sheet(sp)
        except Exception as e:  # noqa: BLE001  一页坏了不该拖死整次扫描
            local_skipped[f"{sp.name}"] = f"解析失败：{type(e).__name__}"
            continue

        for c in sh.get("comps") or []:
            a = sh["page_attrs"].get(c["id"]) or {}
            des = (a.get("Designator") or "").strip()
            if not DES_RE.match(des):
                continue
            dev = sh["devices"].get((a.get("Device") or "").strip()) or {}
            da = dev.get("attributes") or {}
            model = (a.get("Manufacturer Part")
                     or (da.get("Manufacturer Part") if isinstance(da, dict) else "")
                     or _ref_model(c["ref"]) or "").strip()
            if not model:
                continue
            pins = _pins_of(sh["pins"].get(c["ref"]) or [])
            why = _usable(pins)
            if why:
                local_skipped[model] = why
                continue

            entry = {
                "name": model,
                "footprint": (_name_of(da.get("FootprintName"))
                              or _name_of(da.get("Supplier Footprint")) or ""),
                "lcsc": (a.get("Supplier Part") or _ref_lcsc(c["ref"]) or "").strip(),
                "pins": pins,
                "from": str(eprj),
                "sheet": sp.name,
                "designator": des,
                "hits": 1,
            }
            merge(out, entry)

    if rejected is not None:
        for k, v in local_skipped.items():
            rejected.setdefault(k, v)
    return out


def merge(into: dict, entry: dict) -> None:
    """同型号合并。脚数或脚名对不上 → 记冲突，最后整条剔掉。"""
    key = _norm(entry["name"])
    if not key:
        return
    old = into.get(key)
    if not old:
        into[key] = entry
        return

    if len(old["pins"]) != len(entry["pins"]):
        old["conflict"] = (f"脚数不一致：{len(old['pins'])} 脚（{old.get('from')}）"
                           f" vs {len(entry['pins'])} 脚（{entry.get('from')}）")
        return
    for x, y in zip(old["pins"], entry["pins"]):
        if x["name"] != y["name"]:
            old["conflict"] = (f"脚 {x['n']} 名字不一致："
                               f"{x['name'] or '(空)'} vs {y['name'] or '(空)'}"
                               f"（{entry.get('from')}）")
            return
    old["hits"] = int(old.get("hits") or 1) + 1
    if not old.get("footprint") and entry.get("footprint"):
        old["footprint"] = entry["footprint"]
    if not old.get("lcsc") and entry.get("lcsc"):
        old["lcsc"] = entry["lcsc"]


# ---------------------------------------------------------------- 索引文件

def load(path: str | Path | None = None) -> dict:
    p = Path(path) if path else INDEX
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return {}
    return raw.get("parts") or {}


def as_db(index: dict) -> dict:
    """索引 → parts.load() 同一形状（键已归一化）。"""
    db: dict[str, dict] = {}
    for k, v in index.items():
        if v.get("conflict"):
            continue
        db[_norm(k)] = {
            "name": v.get("name") or k,
            "footprint": v.get("footprint") or "",
            "lcsc": v.get("lcsc") or "",
            "pins": [{"n": str(x["n"]), "name": x.get("name", "")}
                     for x in v.get("pins") or []],
            "source": f"本机工程 {Path(v.get('from') or '').name}".strip(),
            "verified": True,       # 引脚表来自工程符号，逐脚照抄，没有推断
            "local": True,
        }
    return db


def scan(roots: list[str | Path], *, max_projects: int = 400,
         max_depth: int = MAX_DEPTH, out: str | Path | None = None,
         progress=None) -> dict:
    """扫一批根目录，产出索引并落盘。返回 {parts, projects, rejected, seconds}。"""
    t0 = time.time()
    projects: list[Path] = []
    for r in roots:
        for p in find_projects(r, max_depth=max_depth):
            if p not in projects:
                projects.append(p)
        if len(projects) >= max_projects:
            break
    projects = projects[:max_projects]

    parts: dict[str, dict] = {}
    rejected: dict[str, str] = {}
    errors: list[dict] = []
    for i, proj in enumerate(projects, 1):
        if progress:
            progress(i, len(projects), proj)
        try:
            got = extract_project(proj, rejected)
        except Exception as e:  # noqa: BLE001
            errors.append({"project": str(proj), "error": f"{type(e).__name__}: {e}"})
            continue
        for entry in got.values():
            merge(parts, entry)

    conflicts = {k: v["conflict"] for k, v in parts.items() if v.get("conflict")}
    for k in conflicts:
        parts.pop(k, None)

    payload = {
        "scannedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "roots": [str(r) for r in roots],
        "projects": [str(p) for p in projects],
        "parts": parts,
        "rejected": rejected,
        "conflicts": conflicts,
        "errors": errors,
        "seconds": round(time.time() - t0, 2),
    }
    if out is not False:
        dest = Path(out) if out else INDEX
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="扫本机工程，把用过的器件做成型号库")
    ap.add_argument("roots", nargs="*", help="要扫的目录（默认：本工程 samples 与当前目录）")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-projects", type=int, default=400)
    ap.add_argument("--depth", type=int, default=MAX_DEPTH)
    ap.add_argument("--list", action="store_true", help="只列出索引里已有的型号")
    a = ap.parse_args(argv)

    if a.list:
        idx = load(a.out)
        print(f"索引里 {len(idx)} 个型号：")
        for k in sorted(idx):
            v = idx[k]
            print(f"  {v['name']:<22} {v.get('footprint','')[:32]:<32} "
                  f"{len(v.get('pins') or [])} 脚  用过 {v.get('hits', 1)} 次")
        return 0

    roots = a.roots or [str(ROOT / "samples"), str(Path.cwd())]
    res = scan(roots, max_projects=a.max_projects, max_depth=a.depth, out=a.out,
               progress=lambda i, n, p: print(f"[{i}/{n}] {p.name}"))
    print(f"\n工程 {len(res['projects'])} 个　型号 {len(res['parts'])} 个　"
          f"冲突剔除 {len(res['conflicts'])} 个　{res['seconds']}s")
    for k, why in list(res["conflicts"].items())[:5]:
        print(f"  ! {k}: {why[:110]}")
    for e in res["errors"][:3]:
        print(f"  x {e['project']}: {e['error'][:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
