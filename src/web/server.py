"""改版推演的本地交互界面（只读）。

    python -m src.web            # 起在 127.0.0.1:8899，浏览器打开
    python -m src.web --port 9000 --host 127.0.0.1

设计约束（与项目纪律一致）：
1. **只读**：这个服务不会往你的工程里写任何字节，所有推演都在内存里做；
   落地动作由 RUN 里那 5 步人工清单承担。
2. **只绑本机**：默认 127.0.0.1，不对外暴露。
3. **零依赖**：只用标准库 http.server，不需要装 flask/uvicorn。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent import catalog, pipeline  # noqa: E402
from src.agent.report import to_dict  # noqa: E402
from src.agent.session import Session  # noqa: E402
from src.web import boardview  # noqa: E402

HERE = Path(__file__).resolve().parent
INDEX = HERE / "index.html"

# 一块板一段对话。key 是工程目录，值是该板的 Session。
# 换工程不清会话（各板各一份），但同一块板上连续说几句要能接上。
SESSIONS: dict[str, Session] = {}
_SESS_LOCK = threading.Lock()


def session_for(project: str) -> Session:
    key = str(Path(project).resolve())
    with _SESS_LOCK:
        if key not in SESSIONS:
            SESSIONS[key] = Session()
        return SESSIONS[key]


def _project_id(path: str) -> str:
    """工程的稳定 id：路径摘要。界面用 path 不受影响，但 API 消费者要一个
    不随顺序变、不随显示名变的键 —— 以前这个字段是 None，调用方只能自己拼路径。"""
    return hashlib.sha1(path.replace("\\", "/").lower().encode("utf-8")).hexdigest()[:10]


def list_projects() -> list[dict]:
    """列出可选的工程：本机 LCEDA 工程 + 仓库里的多层样本。

    样本单独分组，因为它们是**验证用**的第三方/合成板，不是用户自己的工程。
    """
    out: list[dict] = []
    try:
        from src import config
        base = config.projects_dir()
    except Exception:  # noqa: BLE001
        base = None
    if base and Path(base).exists():
        for p in sorted(Path(base).iterdir()):
            if p.is_dir() and any(p.glob("*.eprj3")):
                out.append({"id": _project_id(str(p)), "name": p.name,
                            "path": str(p), "valid": True, "kind": "local"})

    samples = ROOT / "samples"
    if samples.exists():
        for p in sorted(samples.rglob("*.eprj3")):
            d = p.parent
            if len(d.relative_to(samples).parts) > 3:
                continue
            label = "四层样本" if "4layer" in str(d).lower() and "synthetic" not in str(d).lower() \
                else ("六层样本（合成）" if "6layer" in str(d).lower() else d.name)
            out.append({"id": _project_id(str(d)), "name": f"[{label}] {d.name}",
                        "path": str(d), "valid": True, "kind": "sample"})
    # 样本排前面（它们是拿来看效果的），四层板第一 —— 它是官方真实板，
    # 六层是合成变体，顺序反了会让人先看到一个"假"板。
    def _rank(x: dict):
        name = x["name"]
        if x.get("kind") == "sample":
            return (0, 0 if "四层" in name else 1, name)
        return (1, 0, name)

    out.sort(key=_rank)
    return out


def run_one(text: str, project: str, **kw) -> dict:
    t0 = time.time()
    # 带上这块板的会话：「这几颗」「刚才那批」才有落点。
    sess = session_for(project)
    run = pipeline.run(text, project, session=sess, **kw)
    d = to_dict(run)
    d["elapsed"] = round(time.time() - t0, 2)
    d["session"] = sess.digest()
    return d


class Handler(BaseHTTPRequestHandler):
    server_version = "refit/1.0"

    def log_message(self, fmt, *args):  # 静音访问日志，只在出错时说话
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        path = urlparse(self.path).path          # 去掉 ?q=... 这类查询串再比路由
        if path in ("/", "/index.html"):
            if not INDEX.exists():
                return self._send(500, b"index.html missing", "text/plain")
            return self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        if self.path.startswith("/api/projects"):
            return self._json({"projects": list_projects()})
        if self.path.startswith("/api/catalog"):
            return self._catalog()
        if self.path.startswith("/api/board"):
            return self._board()
        if self.path.startswith("/api/ping"):
            return self._json({"ok": True, "t": time.time()})
        if self.path.startswith("/api/library"):
            return self._library()
        if self.path.startswith("/api/session"):
            qs = parse_qs(urlparse(self.path).query)
            project = (qs.get("project") or [""])[0]
            if not project:
                return self._json({"error": "缺 project"}, 400)
            return self._json(session_for(project).digest())
        return self._send(404, b"not found", "text/plain")

    def _library(self):
        """型号库概况：内置多少、本机工程扫到多少、上次扫描是什么时候。"""
        try:
            from src.agent import libscan, parts
            idx = libscan.load()
            db = parts.load()
            builtin = sum(1 for v in db.values()
                          if not v.get("local") and "eda-live" not in str(v.get("source")))
            eds = sum(1 for v in db.values() if "eda-live" in str(v.get("source")))
            local = sum(1 for v in db.values() if v.get("local"))
            meta = {}
            p = libscan.INDEX
            if p.exists():
                try:
                    meta = json.loads(p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    meta = {}
            return self._json({
                "total": len(db), "builtin": builtin, "edaCache": eds, "local": local,
                "indexed": len(idx),
                "scannedAt": meta.get("scannedAt") or "",
                "projects": len(meta.get("projects") or []),
                "roots": meta.get("roots") or [],
                "rejected": len(meta.get("rejected") or {}),
                "conflicts": meta.get("conflicts") or {},
                "home": str(Path.home()),
                "samples": str(ROOT / "samples"),
                "note": "本机索引只从工程文件里抄引脚名，一个脚都不猜；冲突的型号整条剔掉",
            })
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _board(self):
        """板级视图：布局 / 走线 / 单器件放大。没有 PCB 就如实回来，不画假图。"""
        qs = parse_qs(urlparse(self.path).query)
        project = (qs.get("project") or [""])[0].strip()
        des = (qs.get("des") or [""])[0].strip() or None
        label = (qs.get("label") or [""])[0]
        mode = (qs.get("mode") or ["layout"])[0]
        if not project or not Path(project).exists():
            return self._json({"error": f"工程目录不存在：{project}"}, 400)
        try:
            v = boardview.view(project, with_tracks=(mode == "tracks"))
            if mode == "tracks":
                svg = boardview.svg_tracks(v)
            elif mode == "part" and des:
                svg = boardview.svg_part(v, des, label=label)
            else:
                svg = boardview.svg_layout(v, highlight=des, label=label)
            return self._json({
                "svg": svg, "mode": mode,
                "board": v["size"], "layers": v["layerCount"],
                "components": len(v["components"]),
                "tracks": len(v["tracks"]),
                "pcb": v["pcb"],
                # 板上到底有没有这颗：没有就别在 tab 上写「U1 放大」——
                # 点进去是一张整板图，"放大"两个字会让人以为读错了板。
                "hasDes": (any((c.get("designator") or "") == des
                               for c in (v.get("components") or [])) if des else None),
                "note": ("按 .epcb2 真实坐标绘制；不含丝印、铜皮填充与 3D 外观" ),
            })
        except boardview.NoPcb as e:
            return self._json({"nopcb": str(e)}, 200)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _catalog(self):
        qs = parse_qs(urlparse(self.path).query)
        project = (qs.get("project") or [""])[0].strip()
        if not project:
            return self._json({"error": "缺少 project 参数"}, 400)
        if not Path(project).exists():
            return self._json({"error": f"工程目录不存在：{project}"}, 400)
        try:
            return self._json(catalog.load(project))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        if self.path.startswith("/api/session/reset"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:  # noqa: BLE001
                body = {}
            project = (body.get("project") or "").strip()
            if not project:
                return self._json({"error": "缺 project"}, 400)
            session_for(project).reset()
            return self._json({"ok": True, "session": session_for(project).digest()})
        if self.path.startswith("/api/pins"):
            return self._pins()
        if self.path.startswith("/api/scan"):
            return self._scan()
        if self.path.startswith("/api/tracks"):
            return self._tracks()
        if not self.path.startswith("/api/run"):
            return self._send(404, b"not found", "text/plain")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._json({"error": "请求体不是合法 JSON"}, 400)

        text = (body.get("text") or "").strip()
        project = (body.get("project") or "").strip()
        if not text:
            return self._json({"error": "说一句要改什么，例如「把 U1 换成 GD32E230C8T6」"}, 400)
        if not project:
            return self._json({"error": "先选一个工程"}, 400)
        if not Path(project).exists():
            return self._json({"error": f"工程目录不存在：{project}"}, 400)

        try:
            return self._json(run_one(text, project))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _scan(self):
        """扫本机工程，把它们用过的器件引脚表收进型号库。

        只读工程文件；写的是本仓库 runs/local-index.json，不碰用户的工程。
        """
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._json({"error": "请求体不是合法 JSON"}, 400)

        roots = [str(r).strip() for r in (body.get("roots") or []) if str(r).strip()]
        if not roots:
            roots = [str(ROOT / "samples")]
        bad = [r for r in roots if not Path(r).exists()]
        if bad:
            return self._json({"error": f"目录不存在：{'、'.join(bad)}"}, 400)

        from src.agent import libscan
        try:
            res = libscan.scan(roots, max_projects=int(body.get("maxProjects") or 200),
                               max_depth=int(body.get("depth") or 4))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        # 扫完把新增的型号列出来，让用户看见「这次扫到了什么」
        parts_out = [{"name": v["name"], "footprint": v.get("footprint", ""),
                      "pins": len(v.get("pins") or []), "hits": v.get("hits", 1)}
                     for v in sorted(res["parts"].values(), key=lambda x: -int(x.get("hits") or 1))]
        return self._json({
            "projects": len(res["projects"]), "parts": len(res["parts"]),
            "seconds": res["seconds"], "roots": res["roots"],
            "conflicts": res["conflicts"], "rejected": res["rejected"],
            "errors": res["errors"], "list": parts_out[:60],
            "projectList": [Path(p).name for p in res["projects"]][:40],
        })

    def _tracks(self):
        """走线图 + 换版脚的标注：整板一张看位置，器件周边一张看具体哪几个脚。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._json({"error": "请求体不是合法 JSON"}, 400)
        project = (body.get("project") or "").strip()
        des = (body.get("des") or "").strip() or None
        rows = body.get("rows") or []
        if not project or not Path(project).exists():
            return self._json({"error": f"工程目录不存在：{project}"}, 400)
        try:
            v = boardview.view(project, with_tracks=True)
            out = boardview.tracks_pair(v, des, rows, label=body.get("label") or "")
            out.update({"size": v["size"], "layers": v["layerCount"],
                        "tracks": len(v["tracks"]), "pcb": v["pcb"]})
            return self._json(out)
        except boardview.NoPcb as e:
            return self._json({"nopcb": str(e)}, 200)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _pins(self):
        """换版前后对比图：同一份逐脚数据，左右两栏同序对齐。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._json({"error": "请求体不是合法 JSON"}, 400)
        rows = body.get("rows") or []
        des = (body.get("des") or "U1").strip()
        if not rows:
            return self._json({"error": "没有逐脚数据，画不出对比图"}, 400)
        try:
            return self._json({
                "before": boardview.svg_pins(None, des, rows, side="before",
                                             title="改前", part=body.get("from") or ""),
                "after": boardview.svg_pins(None, des, rows, side="after",
                                            title="改后", part=body.get("to") or ""),
                "changed": [r for r in rows if r.get("changed")],
            })
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="改版推演本地界面（只读，不写工程）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--open", action="store_true", help="起服务后自动开浏览器")
    a = ap.parse_args(argv)

    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    url = f"http://{a.host}:{a.port}/"
    print(f"改版推演界面：{url}")
    print("只读模式：不会改写任何工程文件。Ctrl+C 退出。")
    if a.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
