"""REFIT · MCP 服务（stdio）

宿主（任何支持 MCP 的 Agent / 客户端）把 JSON-RPC 一行一行喂到 stdin，
这里回一行一行 JSON。支持的三个方法：

    initialize      握手，报协议版本与 serverInfo
    tools/list      列 6 个只读工具
    tools/call      调工具

工具全部只读：跑推演、查体检、查器件/网络、看能力边界、看约定好的用例。
没有一个工具会写工程 —— 与项目主张一致（写接口不可靠，落地由人执行）。

    python -m src.mcp
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from src.agent import pipeline
from src.agent.report import to_dict
from src.agent.session import Session
from src.health import inspect as health_mod
from src.ingest.esch import load_design

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "refit", "version": "0.1.0"}

# 判定语义写死在这里，手抄自 src/agent/pipeline.py 的 VERDICT_TEXT。
# 抄一份而不是 import，是因为 MCP 的 tools/list 要在不读工程的情况下也能回答。
VERDICTS = {
    "GO": "可以改：计划成立，按清单落地",
    "HOLD": "建议先看一眼：计划成立，但出现了需要人判断的变化",
    "REFUSE": "拒绝执行：存在硬冲突，不产出半成品计划",
    "NEED_INFO": "缺信息：还差一项才能算",
    "ERROR": "读不到工程",
}


# ---------------------------------------------------------------- 工具表
TOOLS: list[dict] = [
    {
        "name": "refit_run",
        "description": ("给一句改版话（如「删除 C5」「把 U1 换成 GD32E230C8T6」），"
                        "返回判定（GO/HOLD/REFUSE/NEED_INFO）、理由、需要人动手的清单。"
                        "只推演，不写工程。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sentence": {"type": "string", "description": "一句中文改版要求"},
                "project": {"type": "string", "description": "工程目录（含 .eprj3）或网表 JSON 路径"},
                "session": {"type": "boolean", "default": False,
                            "description": "同一块板连续调用时传 true，「这几颗」才有落点"},
            },
            "required": ["sentence", "project"],
        },
    },
    {
        "name": "refit_health",
        "description": ("只做电气裕量体检，不改任何东西。返回 error / warn 计数与逐条明细"
                        "（每条带规则、位号、网络、依据）。"),
        "inputSchema": {
            "type": "object",
            "properties": {"project": {"type": "string"}},
            "required": ["project"],
        },
    },
    {
        "name": "refit_query",
        "description": ("按位号或网络名查工程事实：器件的值/封装/每个脚接哪条网，"
                        "或一条网络上挂了哪些脚。只读。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "name": {"type": "string", "description": "位号（U1/C5/J1）或网络名"},
            },
            "required": ["project", "name"],
        },
    },
    {
        "name": "refit_capabilities",
        "description": ("这个工具能信什么、要人看什么、不做什么：判据覆盖地图的三档条目"
                        "（绿/黄/红）+ 四种判定的含义。回答「你凭什么下这个结论」。"),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "refit_list_cases",
        "description": ("列出已预演好的用例（一句话 + 预期判定），用于线上展示页或快速试跑。"
                        "数据来自 tools/export-static.py 导出的静态站。"),
        "inputSchema": {
            "type": "object",
            "properties": {"dir": {"type": "string", "description": "静态站目录，默认 build/static-site"}},
        },
    },
    {
        "name": "refit_explain",
        "description": "解释一种判定是什么意思、什么时候会出现、该怎么处理（不需要工程）。",
        "inputSchema": {
            "type": "object",
            "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)}},
            "required": ["verdict"],
        },
    },
]

VERDICT_HOWTO = {
    "GO": "硬件与约束全部对得上。按返回的「需要你动手」清单人工执行；工具自己不写盘。",
    "HOLD": "计划成立，但出现了需要人判断的变化（新隐患、悬空网、只能粗判）。"
            "先看 why 里点名的条目，认可后再落地。",
    "REFUSE": "存在硬冲突（封装不兼容、信号缺失、电源脚缺失、储能电容被当高频去耦改掉等）。"
              "工具不给半成品清单，避免照着错的清单改。",
    "NEED_INFO": "缺位号、缺型号、缺引脚表，或句子没说完。把缺的那一项补上再来一次。",
    "ERROR": "工程读不进来：路径不对、文件损坏、或不是 .eprj3 / 网表 JSON。",
}


# ---------------------------------------------------------------- 工具实现
def _need_project(project: str) -> Path:
    p = Path(project)
    if not p.exists():
        raise ValueError(f"工程不存在：{p}")
    return p


def tool_run(args: dict) -> dict:
    text = str(args.get("sentence") or "").strip()
    if not text:
        raise ValueError("sentence 不能为空")
    proj = _need_project(str(args.get("project") or ""))
    sess = Session() if args.get("session") else None
    run = pipeline.run(text, str(proj), session=sess)
    d = to_dict(run)
    # MCP 的回答要能直接读：判定 + 理由 + 动手清单，steps 只留阶段名与结论。
    return {
        "verdict": d.get("verdict"),
        "verdictText": d.get("verdictText"),
        "systemVerdict": d.get("systemVerdict") or "",
        "why": d.get("why") or [],
        "steps": [{"title": s.get("title"), "status": s.get("status"),
                   "detail": s.get("detail")} for s in (d.get("steps") or [])],
        "manual": d.get("manual") or [],
        "readonly": True,
        "note": "本工具不改工程：沙盘在内存里推演，落地由人执行。",
    }


def tool_health(args: dict) -> dict:
    proj = _need_project(str(args.get("project") or ""))
    graph = load_design(proj)
    nets = list(graph.get("nets") or {})
    rails = health_mod.infer_rails(nets)
    res = health_mod.inspect(graph, rails)
    return {
        "summary": res["summary"],
        "findings": res["findings"],
        "rails": res["rails"],
        "unsupported": res.get("unsupported") or [],
        "readonly": True,
    }


def tool_query(args: dict) -> dict:
    proj = _need_project(str(args.get("project") or ""))
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("name 不能为空")
    graph = load_design(proj)
    comps = graph.get("components") or {}
    nets = graph.get("nets") or {}
    pins = graph.get("pins") or {}

    if name in comps:
        pins_of = [p for p in pins.values() if p.get("designator") == name]
        pins_of.sort(key=lambda p: (len(str(p.get("number"))), str(p.get("number"))))
        return {
            "kind": "component",
            "designator": name,
            "component": comps[name],
            "pins": [{"number": p.get("number"), "name": p.get("name"), "net": p.get("net")}
                     for p in pins_of],
            "nets": sorted({p.get("net") for p in pins_of if p.get("net")}),
            "readonly": True,
        }
    if name in nets:
        members = [{"designator": p.get("designator"), "number": p.get("number"), "name": p.get("name")}
                   for p in pins.values() if p.get("net") == name]
        members.sort(key=lambda m: (str(m["designator"]), str(m["number"])))
        return {"kind": "net", "net": name, "memberCount": len(members),
                "members": members, "readonly": True}
    raise ValueError(f"工程里没有位号或网络叫「{name}」")


def _coverage_items() -> dict:
    """从 docs/COVERAGE.md 现读三档条目 —— 不另存一份，避免表和代码各说各的。"""
    path = ROOT / "docs" / "COVERAGE.md"
    out: dict[str, list[str]] = {"green": [], "yellow": [], "red": []}
    if not path.exists():
        return out
    tier = None
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("## "):
            if s.startswith("## 绿"):
                tier = "green"
            elif s.startswith("## 黄"):
                tier = "yellow"
            elif s.startswith("## 红"):
                tier = "red"
            else:
                tier = None
            continue
        if tier and s.startswith("| **"):
            # 行形如 `| **封装闸** | 源/目标封装名不同…`：按 ** 切成 ['| ', '封装闸', ' | …']
            parts = s.split("**")
            name = parts[1].strip() if len(parts) > 1 else ""
            if name:
                out[tier].append(name)
    return out


def tool_capabilities(args: dict | None = None) -> dict:
    cov = _coverage_items()
    return {
        "verdicts": VERDICTS,
        "tiers": {
            "green": {"label": "能信（自动判定，可复算）", "items": cov["green"]},
            "yellow": {"label": "粗判（会给结论，标注要你看一眼）", "items": cov["yellow"]},
            "red": {"label": "不做（明说，不假装能做）", "items": cov["red"]},
        },
        "counts": {"green": len(cov["green"]), "yellow": len(cov["yellow"]), "red": len(cov["red"])},
        "readonly": True,
        "note": "条目现读自 docs/COVERAGE.md，每条都钉着测试。",
    }


def tool_list_cases(args: dict) -> dict:
    d = Path(str(args.get("dir") or (ROOT / "build" / "static-site")))
    run_dir = d / "run"
    if not run_dir.exists():
        return {"cases": [], "note": f"没有静态站数据（{run_dir}）。先跑 python tools/export-static.py"}
    out = []
    for f in sorted(run_dir.glob("*.json")):
        try:
            run = (json.loads(f.read_text(encoding="utf-8")) or {}).get("run") or {}
        except Exception:  # noqa: BLE001
            continue
        out.append({"id": f.stem, "sentence": run.get("text"),
                    "verdict": run.get("verdict"), "project": run.get("project")})
    return {"cases": out, "count": len(out), "readonly": True}


def tool_explain(args: dict) -> dict:
    v = str(args.get("verdict") or "").upper()
    if v not in VERDICTS:
        raise ValueError(f"没有这种判定：{v}（可选 {', '.join(VERDICTS)}）")
    return {"verdict": v, "meaning": VERDICTS[v], "howto": VERDICT_HOWTO[v]}


HANDLERS = {
    "refit_run": tool_run,
    "refit_health": tool_health,
    "refit_query": tool_query,
    "refit_capabilities": tool_capabilities,
    "refit_list_cases": tool_list_cases,
    "refit_explain": tool_explain,
}


# ---------------------------------------------------------------- JSON-RPC
def _text(payload: Any) -> dict:
    body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": body}], "isError": False}


def _err(req_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle(msg: dict) -> dict | None:
    """处理一条 JSON-RPC。通知（无 id）一律不回。"""
    method = msg.get("method")
    req_id = msg.get("id", None)
    params = msg.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": ("REFIT 是约束保全式工程改版 Agent：给一句改版话，它做完整判断并自证"
                             "「除预期改动外零差异」。所有工具只读，不写工程。"),
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        fn = HANDLERS.get(name)
        if fn is None:
            return _err(req_id, -32602, f"没有这个工具：{name}")
        try:
            return {"jsonrpc": "2.0", "id": req_id, "result": _text(fn(params.get("arguments") or {}))}
        except ValueError as e:
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": str(e)}], "isError": True}}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": req_id,
                    "result": {"content": [{"type": "text", "text": f"内部错误：{e}"}], "isError": True}}
    if req_id is None:
        return None
    return _err(req_id, -32601, f"不支持的方法：{method}")


def _read_message(stream) -> dict | None:
    """读一条消息。两种帧都认：一行一个 JSON，或 LSP 式 `Content-Length: N` + 空行 + 正文。"""
    while True:
        line = stream.readline()
        if not line:
            return None
        s = line.strip()
        if not s:
            continue
        if s.lower().startswith("content-length:"):
            try:
                n = int(s.split(":", 1)[1].strip())
            except ValueError:
                return {"__bad__": "Content-Length 不是数字"}
            while True:                      # 吃掉表头剩下的行
                h = stream.readline()
                if not h or not h.strip():
                    break
            body = stream.read(n)
            try:
                return json.loads(body)
            except Exception:  # noqa: BLE001
                return {"__bad__": "正文不是 JSON"}
        try:
            return json.loads(s)
        except Exception:  # noqa: BLE001
            return {"__bad__": "这一行不是 JSON"}


def main(argv: list[str] | None = None) -> int:
    try:                                  # Windows 控制台默认不是 utf-8
        sys.stdin.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    stdin, stdout = sys.stdin, sys.stdout
    while True:
        msg = _read_message(stdin)
        if msg is None:
            return 0
        if "__bad__" in msg:
            out = _err(None, -32700, msg["__bad__"])
        else:
            out = handle(msg)
        if out is None:
            continue
        stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        stdout.flush()


if __name__ == "__main__":
    raise SystemExit(main())
