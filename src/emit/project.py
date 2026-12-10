"""复制工程、快照哈希 —— 用来证明「原工程一字节没动」。

`snapshot()` 只读盘、只算哈希；`mirror()` 把整个工程目录搬到新位置。
两个函数都不认识 EDA 格式，也不改任何内容，所以可以独立测试。
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path


def project_root(p: str | Path) -> Path:
    """接受「工程目录」或「.eprj3 文件」，都归一成工程目录。"""
    p = Path(p)
    if p.is_file():
        return p.parent
    return p


def project_file(p: str | Path) -> Path | None:
    """工程目录里的 .eprj3 索引文件（没有就返回 None）。"""
    root = project_root(p)
    hits = sorted(root.glob("*.eprj3"))
    return hits[0] if hits else None


def snapshot(root: str | Path) -> dict:
    """工程目录的指纹：逐文件 sha256 + 总量。

    哈希的是**文件内容**，不是 mtime：复制一份工程后 mtime 全会变，
    用 mtime 比会得到一堆假差异。
    """
    root = Path(root)
    files: dict[str, dict] = {}
    total = 0
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(root).as_posix()
        data = f.read_bytes()
        files[rel] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        total += len(data)
    digest = hashlib.sha256()
    for rel in sorted(files):
        digest.update(rel.encode("utf-8"))
        digest.update(files[rel]["sha256"].encode("ascii"))
    return {"root": str(root), "files": files, "count": len(files),
            "bytes": total, "digest": digest.hexdigest()}


def diff_snapshot(a: dict, b: dict) -> dict:
    """两份快照的差异（按相对路径）。文件被改、被删、被加都算差异。"""
    fa, fb = a["files"], b["files"]
    changed = sorted(r for r in fa if r in fb and fa[r]["sha256"] != fb[r]["sha256"])
    removed = sorted(r for r in fa if r not in fb)
    added = sorted(r for r in fb if r not in fa)
    return {"same": not (changed or removed or added),
            "changed": changed, "removed": removed, "added": added}


def mirror(src: str | Path, dst: str | Path, force: bool = False) -> dict:
    """把工程整份复制到 dst。

    dst 已存在且非空时**默认拒绝**：覆盖一个已有目录，等于把一个可能的旧副本
    和新副本混在一起，后面所有"回读比对"都失去意义。要覆盖就显式给 force，
    且只允许覆盖「我们自己上一次生成的副本」（目录里有 REFIT-CHANGES.json）。
    """
    src, dst = project_root(src), Path(dst)
    if not src.is_dir():
        raise FileNotFoundError(f"工程目录不存在：{src}")
    if dst.exists():
        if not dst.is_dir():
            raise FileExistsError(f"{dst} 已存在且不是目录")
        if any(dst.iterdir()):
            ours = (dst / "REFIT-CHANGES.json").exists()
            if not (force and ours):
                raise FileExistsError(
                    f"{dst} 已存在且非空" + ("（不是本工具生成的副本，不覆盖）" if not ours else
                                        "（要覆盖请显式加 force）"))
            shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=True)
    snap = snapshot(dst)
    return {"src": str(src), "dst": str(dst),
            "files": snap["count"], "bytes": snap["bytes"]}
