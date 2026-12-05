"""通过 GitHub REST API 提交本地 git 变更（绕过 git push 的 TLS/代理问题）。

背景：本机到 github.com:443 的代理隧道时常 502，而 api.github.com 稳定可达。
本脚本用 PAT 走 Contents/Git Data API，把「本地 HEAD 相对远端 base 的改动」
复制成一个远端 commit，绕开 git 的传输层。

用法：
    set GH_TOKEN=ghp_xxx
    python tools/gh_push.py --repo 1demon5/refit --base 91a2b00

依赖：Python 3.9+ 标准库。凭证只从环境变量读，不落盘。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"


def req(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    url = path if path.startswith("http") else f"{API}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Authorization", f"Bearer {token}")
    r.add_header("Accept", "application/vnd.github+json")
    r.add_header("User-Agent", "refit-gh-push")
    if data:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            body = resp.read().decode()
            return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:300]
        raise RuntimeError(f"{method} {path} -> {e.code}: {detail}") from e


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="owner/name")
    ap.add_argument("--base", help="本地起点 sha；省略则读 .gh_last_pushed")
    ap.add_argument("--branch", default="main")
    args = ap.parse_args()

    if not args.base:
        rec = os.path.join(".", ".gh_last_pushed")
        if os.path.exists(rec):
            args.base = open(rec).read().strip()
            print(f"沿用上次推送点: {args.base[:8]}")
        else:
            print("缺少 --base，且无 .gh_last_pushed 记录", file=sys.stderr)
            return 2

    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        print("缺少 GH_TOKEN 环境变量", file=sys.stderr)
        return 2

    # 1) 远端当前 head
    ref = req("GET", f"/repos/{args.repo}/git/ref/heads/{args.branch}", token)
    remote_sha = ref["object"]["sha"]
    base_tree = req("GET", f"/repos/{args.repo}/git/commits/{remote_sha}", token)["tree"]["sha"]
    print(f"远端 head: {remote_sha[:8]}")

    # 2) 本地相对 base 的改动
    files = [f for f in git("diff", "--name-only", args.base, "HEAD").splitlines() if f.strip()]
    if not files:
        print("没有差异，无需提交")
        return 0
    print(f"待推送: {len(files)} 个文件")

    # 3) 建 blob
    tree_entries = []
    for path in files:
        full = os.path.join(".", path)
        if not os.path.exists(full):
            print(f"  [skip] {path} 已删除（本脚本暂不处理删除）")
            continue
        raw = open(full, "rb").read()
        blob = req(
            "POST",
            f"/repos/{args.repo}/git/blobs",
            token,
            {"content": base64.b64encode(raw).decode(), "encoding": "base64"},
        )
        tree_entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        print(f"  blob {path} ({len(raw)} B)")

    if not tree_entries:
        print("无可推送内容")
        return 1

    # 4) 建 tree / commit / 更新 ref
    tree = req(
        "POST",
        f"/repos/{args.repo}/git/trees",
        token,
        {"base_tree": base_tree, "tree": tree_entries},
    )
    msg = git("log", "-1", "--pretty=%B")
    commit = req(
        "POST",
        f"/repos/{args.repo}/git/commits",
        token,
        {"message": msg, "tree": tree["sha"], "parents": [remote_sha]},
    )
    req("PATCH", f"/repos/{args.repo}/git/refs/heads/{args.branch}", token, {"sha": commit["sha"], "force": False})

    # 5) 回读校验
    after = req("GET", f"/repos/{args.repo}/git/ref/heads/{args.branch}", token)["object"]["sha"]
    ok = after == commit["sha"]
    if ok:
        # 记录本地推送点，供下次计算 diff（远端 sha 与本地不同，靠它对齐）
        open(os.path.join(".", ".gh_last_pushed"), "w").write(git("rev-parse", "HEAD"))
    print(f"\n远端 head -> {after[:8]}  {'[PASS]' if ok else '[FAIL] 回读不一致'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
