"""Refit 运行环境配置。

**设计原则：所有机器相关的绝对路径只在这个文件里出现一次。**
换一台机器只需设两个环境变量，不改任何代码：

    REFIT_PROJECTS   EDA 工程根目录（.eprj3 所在目录）
    REFIT_EDA_EXE     lceda-pro 可执行文件完整路径

未设置时按常见默认位置探测，探测失败会给出明确的下一步指引，
而不是抛一个 "FileNotFoundError" 让人猜。

用法：
    python -m src.config            # 打印环境体检
    python -m src.config --json     # 机器可读
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

# 仓库根（本文件在 <root>/src/config.py）
ROOT = Path(__file__).resolve().parents[1]

# 本机已验证过的可执行文件候选位置。仅作探测，不强制。
_EXE_CANDIDATES = (
    r"D:\eda\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
)

# EDA 工程目录的相对候选（相对用户主目录）
_PROJ_CANDIDATES = (
    Path("Documents") / "LCEDA-Pro" / "projects",
    Path("OneDrive") / "Documents" / "LCEDA-Pro" / "projects",
    Path("LCEDA-Pro") / "projects",
)


def _first_existing(paths) -> Path | None:
    for p in paths:
        try:
            if p and p.exists():
                return p
        except OSError:
            continue
    return None


def projects_dir() -> Path | None:
    """EDA 工程根目录。可用 REFIT_PROJECTS 覆盖。"""
    env = os.environ.get("REFIT_PROJECTS")
    if env:
        p = Path(env).expanduser()
        return p if p.exists() else None
    home = Path.home()
    return _first_existing(home / c for c in _PROJ_CANDIDATES)


def eda_exe() -> str | None:
    """lceda-pro 可执行文件。可用 REFIT_EDA_EXE 覆盖。找不到返回 None（不抛错）。"""
    env = os.environ.get("REFIT_EDA_EXE")
    if env and Path(env).exists():
        return env
    found = _first_existing(Path(c) for c in _EXE_CANDIDATES)
    if found:
        return str(found)
    return shutil.which("lceda-pro") or shutil.which("easyeda-cli") or shutil.which("easyeda-pro")


def project(name: str, *, must_exist: bool = True) -> Path:
    """取某个测试工程目录下的 .eprj3 路径。

    >>> project("REFITCaseA")
    WindowsPath('.../LCEDA-Pro/projects/REFITCaseA/REFITCaseA.eprj3')
    """
    base = projects_dir()
    if base is None:
        raise RuntimeError(
            "找不到 EDA 工程目录。请设置环境变量 REFIT_PROJECTS 指向 "
            "LCEDA-Pro 的 projects 目录，例如：\n"
            r"    set REFIT_PROJECTS=C:\Users\<你>\Documents\LCEDA-Pro\projects"
        )
    p = base / name / f"{name}.eprj3"
    if must_exist and not p.exists():
        raise FileNotFoundError(f"工程不存在：{p}")
    return p


def evidence(*parts: str) -> Path:
    """证据文件路径（仓库内相对路径）。"""
    return ROOT.joinpath("evidence", *parts)


def health() -> dict:
    """环境体检。返回结构化结果，供 doctor() 打印。"""
    py_ok = sys.version_info >= (3, 10)
    exe = eda_exe()
    proj = projects_dir()

    checks = []

    # 1. Python
    checks.append({
        "item": "Python",
        "ok": py_ok,
        "value": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "hint": "" if py_ok else "需要 3.10+（用到了 `X | None` 语法）",
    })

    # 2. 第三方依赖：核心模块（src/）零依赖，只有生成对比图用 pillow。
    #    所以这里不把任何第三方包当作"必需"——缺了也不影响自检。
    try:
        import PIL  # noqa: F401
        pil_v = "已装"
    except ImportError:
        pil_v = "未装（可选）"
    checks.append({
        "item": "依赖 pillow",
        "ok": True,                      # 可选依赖，不参与判定
        "value": pil_v,
        "hint": "" if pil_v == "已装" else "仅生成对比图需要：pip install pillow",
    })

    # 3. EDA 客户端
    checks.append({
        "item": "lceda-pro",
        "ok": bool(exe),
        "value": exe or "未找到",
        "hint": "" if exe else r"设 REFIT_EDA_EXE，例如 set REFIT_EDA_EXE=D:\eda\lceda-pro\lceda-pro.exe",
    })

    # 4. 工程目录
    checks.append({
        "item": "工程目录",
        "ok": bool(proj),
        "value": str(proj) if proj else "未找到",
        "hint": "" if proj else r"设 REFIT_PROJECTS 指向 LCEDA-Pro\projects",
    })

    # 5. 证据是否齐（离线自检的前提）
    need = [
        "evidence/case-a/graph_before.json",
        "evidence/case-b/b2_before.json",
        "evidence/case-d/g2_before.json",
        "evidence/health/bench.json",
    ]
    got = sum(1 for n in need if (ROOT / n).exists())
    checks.append({
        "item": "证据文件",
        "ok": got == len(need),
        "value": f"{got}/{len(need)}",
        "hint": "" if got == len(need) else "仓库不完整，请 git clone 完整仓库（evidence/ 已入库）",
    })

    return {
        "root": str(ROOT),
        "checks": checks,
        "all_ok_offline": all(c["ok"] for c in checks if c["item"] not in ("lceda-pro", "工程目录")),
        "all_ok_live": all(c["ok"] for c in checks),
    }


def doctor(as_json: bool = False) -> int:
    h = health()
    if as_json:
        print(json.dumps(h, ensure_ascii=False, indent=1))
        return 0 if h["all_ok_live"] else 1

    print(f"Refit 环境体检\n仓库根：{h['root']}\n")
    width = max(len(c["item"]) for c in h["checks"]) + 2
    for c in h["checks"]:
        mark = "OK  " if c["ok"] else "MISS"
        print(f"  [{mark}] {c['item'].ljust(width)} {c['value']}")
        if not c["ok"] and c["hint"]:
            print(f"         {' ' * width} → {c['hint']}")

    print()
    if h["all_ok_live"]:
        print("结论：环境完整，可跑「离线自检」与「现场导出」。")
    elif h["all_ok_offline"]:
        print("结论：可跑「离线自检」（读仓库内已存证据）；现场导出需补上面标 MISS 的项。")
    else:
        print("结论：环境不完整，先按上面的提示补齐。")
    return 0 if h["all_ok_offline"] else 1


if __name__ == "__main__":
    sys.exit(doctor("--json" in sys.argv))
