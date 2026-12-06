"""用官方 easyeda-viewer 把 .eprj3 工程渲染成 PNG —— 不启动 EDA 客户端。

原理：
  1. 本地起一个只监听 127.0.0.1 的 http server，提供工程文件与查看器；
  2. 无头浏览器打开 driver 页，iframe 加载查看器（同源，可直接访问 JS API）；
  3. driver 逐个 fetch 工程文件 → 构造 File[] → loadProject()；
  4. 调 exportImage() 离屏渲染，把 dataURL 回传给 server 落盘。

    python tools/view_export.py <工程目录> -o out.png [--width 2000]
                               [--doc SCH_PAGE|PCB|auto] [--viewer 本地查看器.html]

查看器单文件默认从 https://easyeda.github.io/easyeda-viewer/ 下载并缓存到
tools/.cache/viewer.html（只下一次，之后离线可用）。
"""

from __future__ import annotations

import argparse
import base64
import http.server
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "tools" / ".cache" / "viewer.html"
VIEWER_URL = "https://easyeda.github.io/easyeda-viewer/"

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def find_browser() -> str:
    for p in EDGE_CANDIDATES:
        if Path(p).is_file():
            return p
    raise SystemExit("未找到 Edge / Chrome，可用 --browser 指定")


def ensure_viewer(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    if CACHE.is_file() and CACHE.stat().st_size > 100_000:
        return CACHE
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    print(f"下载查看器 → {CACHE.name} …")
    with urllib.request.urlopen(VIEWER_URL, timeout=60) as r, CACHE.open("wb") as f:
        shutil.copyfileobj(r, f)
    return CACHE


def manifest(proj: Path) -> list[str]:
    """工程内所有文件的相对路径（posix 风格），.eprj3 索引排最前。"""
    out = []
    for p in proj.rglob("*"):
        if p.is_file():
            out.append(p.relative_to(proj).as_posix())
    out.sort(key=lambda s: (not s.endswith(".eprj3"), s))
    return out


DRIVER = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Refit viewer driver</title>
<style>html,body{margin:0;height:100%;overflow:hidden}
iframe{width:100%;height:100%;border:0}
#probe{position:fixed;left:-9999px;top:0;width:1px;height:1px}</style>
</head><body>
<iframe id="v" src="/viewer.html?chrome=canvas&amp;theme=light&amp;lang=zh"></iframe>
<div id="probe"></div>
<script>
const MANIFEST = __MANIFEST__;
const DOC_TYPE = "__DOC__";
const WIDTH = __WIDTH__;
const TOKEN = "__TOKEN__";

function log(msg){
  const d = document.getElementById('probe');
  d.textContent = String(msg).slice(0,200);
  fetch('/log', {method:'POST', body: TOKEN + '\\u0001' + String(msg)}).catch(()=>{});
}
function fail(e){ log('ERROR: ' + (e && (e.message || e))); }

window.addEventListener('error', ev => fail(ev.error || ev.message));

async function boot(){
  const frame = document.getElementById('v');
  await new Promise(r => frame.addEventListener('load', r, {once:true}));
  log('iframe ready');
  const api = frame.contentWindow.easyedaViewer;
  if (!api) throw new Error('easyedaViewer 未注入');
  log('api ' + api.version);

  const files = [];
  for (const rel of MANIFEST){
    const r = await fetch('/files/' + rel);
    if (!r.ok) throw new Error('取文件失败 ' + rel + ' ' + r.status);
    const buf = await r.arrayBuffer();
    files.push(new File([buf], rel, {type: 'application/octet-stream'}));
  }
  log('files ' + files.length);

  await api.loadProject(files, {projectId: 'refit', revision: 'view'});
  const docs = api.listDocuments();
  log('docs ' + docs.length);

  const pick = DOC_TYPE === 'auto'
    ? (docs.find(d => d.docType === 'SCH_PAGE') || docs[0])
    : (docs.find(d => d.docType === DOC_TYPE) || docs.find(d => d.docType === 'SCH_PAGE') || docs[0]);
  if (!pick) throw new Error('无文档可导出');
  log('target ' + pick.title + ' / ' + pick.docType);

  await api.open(pick.nodeId);
  const img = await api.exportImage({nodeId: pick.nodeId, format: 'png', width: WIDTH});
  log('exported ' + img.width + 'x' + img.height);

  await fetch('/save', {method:'POST', body: JSON.stringify({
    token: TOKEN, w: img.width, h: img.height, doc: pick.title, data: img.dataURL
  })});
  log('saved');
  document.title = 'VIEWER_DONE';
}
boot().catch(fail);
</script></body></html>
"""


class Result:
    def __init__(self):
        self.done = threading.Event()
        self.png: bytes | None = None
        self.meta: dict = {}
        self.logs: list[str] = []
        self.error: str | None = None


def serve(proj: Path, viewer: Path, mg: list[str], doc: str, width: int, token: str, res: Result):
    tmp = Path(tempfile.mkdtemp(prefix="refit_view_"))
    (tmp / "viewer.html").write_bytes(viewer.read_bytes())
    (tmp / "driver.html").write_text(
        DRIVER.replace("__MANIFEST__", json.dumps(mg))
              .replace("__DOC__", doc)
              .replace("__WIDTH__", str(width))
              .replace("__TOKEN__", token),
        encoding="utf-8")

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(tmp), **kw)

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/files/"):
                rel = urllib.request.url2pathname(self.path[7:])
                p = proj / rel
                if not p.is_file():
                    self.send_error(404)
                    return
                data = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            super().do_GET()

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(n)
            if self.path == "/log":
                t, _, msg = body.decode("utf-8", "replace").partition("\x01")
                if t == token:
                    res.logs.append(msg)
                    if msg.startswith("ERROR"):
                        res.error = msg
                self.send_response(204)
                self.end_headers()
                return
            if self.path == "/save":
                try:
                    j = json.loads(body)
                    d = j["data"]
                    raw = base64.b64decode(d.split(",", 1)[1])
                    res.png = raw
                    res.meta = {"w": j.get("w"), "h": j.get("h"), "doc": j.get("doc")}
                    res.done.set()
                    self.send_response(200)
                    self.end_headers()
                except Exception as e:  # noqa: BLE001
                    self.send_error(400, str(e))
                return
            self.send_error(404)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, tmp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="用官方查看器把 eprj3 工程导出为 PNG")
    ap.add_argument("project", help=".eprj3 工程目录")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--width", type=int, default=2000)
    ap.add_argument("--doc", default="auto", help="SCH_PAGE / PCB / auto")
    ap.add_argument("--viewer", default=None, help="本地查看器单文件，默认自动下载")
    ap.add_argument("--browser", default=None)
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args(argv)

    proj = Path(a.project).resolve()
    if not proj.is_dir():
        raise SystemExit(f"不是目录：{proj}")
    mg = manifest(proj)
    print(f"工程 {proj.name}：{len(mg)} 个文件")

    viewer = ensure_viewer(a.viewer)
    token = secrets.token_hex(8)
    res = Result()
    srv, tmp = serve(proj, viewer, mg, a.doc, a.width, token, res)
    port = srv.server_address[1]

    exe = a.browser or find_browser()
    cmd = [exe, "--headless=new", "--disable-gpu", "--enable-unsafe-swiftshader",
           "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
           f"--user-data-dir={tmp / 'ud'}",
           f"http://127.0.0.1:{port}/driver.html"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    t0 = time.time()
    ok = res.done.wait(a.timeout)
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        proc.kill()
    srv.shutdown()

    for line in res.logs:
        print(f"  · {line}")

    if not ok or not res.png:
        print(f"导出失败{'：' + res.error if res.error else '（超时）'}")
        return 1

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(res.png)
    print(f"已写出 {out}（{len(res.png)/1024:.0f} KB，"
          f"{res.meta.get('w')}×{res.meta.get('h')}，{res.meta.get('doc')}，"
          f"{time.time()-t0:.1f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
