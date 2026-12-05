"""嘉立创EDA CLI 桥接层：Python 侧统一入口。

职责：
1. 拼装 `lceda-pro invoke` 调用（headless 会话、超时、错误归一）
2. 提供 JS 前导代码（PRELUDE）：已验证的原语，供业务脚本复用
3. 把「返回值 / 错误 / 业务 ok」三层区分开——EDA 的返回值经常撒谎，这里统一兜住

设计约束（来自 docs/known-limits.md）：
- 命名空间小写：sch_SourcePrimitiveWire / pcb_Document / sch_Drc
- 写后必须等 waitForPersistReady；读派生结果前等 waitForAllDocsConsistent
- 连接一律用短引线，不用网络标签（标签会吸附相邻引脚）
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_EXE_CANDIDATES = [
    r"D:\eda\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
]

# 已验证可用的 JS 原语。业务脚本只需拼接自己的逻辑。
PRELUDE = r"""
const __EDA__ = (() => {
  const out = { log: [] };

  function identityOf(ctx) {
    return { projectId: ctx.projectId, schematicName: ctx.schematicName, pageName: ctx.pageName };
  }

  // 读当前工程 + 原理图 + 首页图页
  async function context() {
    let info = null;
    for (let i = 0; i < 25; i++) {
      try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {}
      if (info && info.uuid) break;
      await new Promise(r => setTimeout(r, 1000));
    }
    if (!info || !info.uuid) throw new Error('会话中没有打开的工程');
    // 工程树是异步建起来的：刚 open 完 getAllSchematicsInfo 可能还是空，必须轮询
    let arr = [];
    for (let i = 0; i < 30; i++) {
      try {
        const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
        arr = Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [];
      } catch (e) { arr = []; }
      if (arr.length && arr[0].page && arr[0].page.length) break;
      await new Promise(r => setTimeout(r, 1000));
    }
    if (!arr.length) throw new Error('工程内没有原理图（轮询 30s 仍为空）');
    if (!arr[0].page || !arr[0].page.length) throw new Error('原理图内没有图页（轮询 30s 仍为空）');
    const sch = arr[0];
    const pages = (sch.page || []).map(p => p.name);
    if (!pages.length) throw new Error('原理图内没有图页');
    return {
      projectId: info.uuid, schematicName: sch.name, pages,
      pageName: pages[0],
      ctx: identityOf({ projectId: info.uuid, schematicName: sch.name, pageName: pages[0] }),
      ctxOf(pageName) { return identityOf({ projectId: info.uuid, schematicName: sch.name, pageName }); }
    };
  }

  // 定位器件实际所在图页（图页顺序可能被重排，不能假设首页）
  async function locate(ctxInfo, designator) {
    for (const pg of ctxInfo.pages) {
      const c = ctxInfo.ctxOf(pg);
      try {
        const g = await eda.sch_SourcePrimitiveComponent.get({ ...c, designator });
        const v = g && g.ok ? g.value : g;
        const v0 = Array.isArray(v) ? v[0] : v;
        if (v0 && v0.primitiveId) return { ctx: c, pageName: pg, comp: v0 };
      } catch (e) {}
    }
    return null;
  }

  // 取器件引脚（含连接点坐标与 side）
  async function pinsOf(ctx, designator) {
    const g = await eda.sch_SourcePrimitiveComponent.get({ ...ctx, designator });
    const c = g && g.ok ? g.value : g;
    const c0 = Array.isArray(c) ? c[0] : c;
    if (!c0 || !c0.primitiveId) return [];
    const geo = await eda.sch_SourcePin.getGeometry({ ...ctx, primitiveId: c0.primitiveId });
    return Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
  }

  // 关键原语：用短引线连接引脚（替代网络标签，后者会吸附相邻引脚）
  async function connectPin(ctx, pin, net, len) {
    const L = len || 25;
    let dx = -L, dy = 0;
    if (pin.side === 'right') { dx = L; dy = 0; }
    else if (pin.side === 'top') { dx = 0; dy = L; }
    else if (pin.side === 'bottom') { dx = 0; dy = -L; }
    const r = await eda.sch_SourcePrimitiveWire.add({
      ...ctx, line: [[pin.x, pin.y], [pin.x + dx, pin.y + dy]], net
    });
    return !!(r && r.ok);
  }

  async function persist(projectId) {
    try { await eda.sch_SourceDocument.waitForPersistReady({ projectId, timeoutMs: 60000 }); } catch (e) {}
  }

  async function exportNetlist() {
    // 复用 context()（内含工程树轮询），避免刚 open 完拿到空列表
    let info = null;
    for (let i = 0; i < 30; i++) {
      try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {}
      if (info && info.uuid) break;
      await new Promise(r => setTimeout(r, 1000));
    }
    let arr = [];
    for (let i = 0; i < 30; i++) {
      const r = await eda.dmt_Schematic.getAllSchematicsInfo();
      arr = Array.isArray(r) ? r : (r && r.value) || [];
      if (arr.length && arr[0].page && arr[0].page.length) break;
      await new Promise(r => setTimeout(r, 1000));
    }
    if (!arr.length || !arr[0].page || !arr[0].page.length) throw new Error('原理图或图页未就绪，无法导出网表');
    await eda.dmt_Project.waitForReady(undefined, 30000).catch(() => {});
    const pg = arr[0].page[0];
    await eda.dmt_EditorControl.openDocument(pg.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000);
    const nl = await eda.sch_Netlist.getNetlist();
    return nl || '';
  }

  return { out, context, locate, pinsOf, connectPin, persist, exportNetlist };
})();
"""


def _resolve_exe(exe: str | None) -> str:
    if exe:
        return exe
    for cand in DEFAULT_EXE_CANDIDATES:
        if Path(cand).exists():
            return cand
    found = shutil.which("lceda-pro") or shutil.which("easyeda-pro")
    if not found:
        raise FileNotFoundError("找不到 lceda-pro 可执行文件，请用 exe= 指定路径")
    return found


def invoke(
    session_id: str,
    body: str,
    *,
    args: dict | None = None,
    timeout_ms: int = 300_000,
    exe: str | None = None,
    with_prelude: bool = True,
) -> dict:
    """执行一段 async 函数体，返回 {'ok', 'value'|'error'}。

    body 里可以用 `const ctx = (await __EDA__.context()).ctx;` 拿到身份三元组。
    """
    code = (PRELUDE if with_prelude else "") + body
    exe = _resolve_exe(exe)

    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(code)
        js_path = f.name

    cmd = [exe, "invoke", "--session", session_id, "--code-file", js_path, "--timeout", str(timeout_ms)]
    if args:
        cmd += ["--args", json.dumps(args, ensure_ascii=False)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout_ms / 1000 + 30)
    finally:
        Path(js_path).unlink(missing_ok=True)

    stdout = (proc.stdout or "").strip()
    # CLI 可能夹杂 stderr 噪音；取最后一行合法 JSON
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"ok": False, "error": {"code": "NO_JSON", "message": (stdout or proc.stderr or "")[:300]}}


def open_project(project_path: str, *, headless: bool = True, exe: str | None = None) -> str:
    """打开工程并返回 sessionId。"""
    exe = _resolve_exe(exe)
    proc = subprocess.run(
        [exe, "open", "--path", project_path, "--headless", "true" if headless else "false"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            data = json.loads(line)
            if data.get("ok"):
                return data["value"]["sessionId"]
    raise RuntimeError(f"打开工程失败: {(proc.stdout or proc.stderr)[:300]}")


def close_session(session_id: str, *, exe: str | None = None) -> None:
    exe = _resolve_exe(exe)
    subprocess.run([exe, "session", "close", "--session", session_id, "--destroy"],
                   capture_output=True, timeout=60)
