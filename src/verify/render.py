"""定框渲染：让两个工程的原理图以完全相同的取景出图，像素才可比较。

为什么不用 zoomToAllPrimitives：它按内容自适应，两个工程内容略有差异时缩放与原点都会变，
两张图就无法逐像素对齐。这里固定一个矩形区域（图纸坐标），两次渲染用同一矩形的同一参数。
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.eda import bridge  # noqa: E402

# 固定取景窗口（图纸坐标，y 向上）。覆盖 v10 全部 37 个器件的排布范围并留边。
VIEW = {"left": 250, "right": 880, "top": 660, "bottom": 130}

BODY = r"""
const A = (__CLI__.args || {});
const ctxInfo = await __EDA__.context();
const found = await __EDA__.locate(ctxInfo, 'U3');
const page = found ? found.pageName : ctxInfo.pages[0];
const pg = (await eda.dmt_Schematic.getAllSchematicPagesInfo());
const pgs = Array.isArray(pg) ? pg : (pg && pg.value) || [];
const target = pgs.find(p => p.name === page) || pgs[0];
await eda.dmt_EditorControl.openDocument(target.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(target.uuid, 30000);
await new Promise(r => setTimeout(r, 600));

// 适应全部：两态共用同一个 A4 图框，「适应全部」按整幅图纸取景，两次取景因此天然对齐。
// 不用 zoomToRegion（实测取景不稳定，第二次可能作用到别的画布上）。
await eda.dmt_EditorControl.zoomToAllPrimitives();
await new Promise(r => setTimeout(r, 900));

const blob = await eda.dmt_EditorControl.getCurrentRenderedAreaImage();
const b64 = await new Promise((resolve) => {
  const rd = new FileReader();
  rd.onload = () => resolve(String(rd.result).split(',')[1] || '');
  rd.onerror = () => resolve('');
  rd.readAsDataURL(blob);
});
return { page, pageUuid: target.uuid, blobSize: blob && blob.size, b64 };
"""


def render_in_session(sid: str, out_png: Path) -> dict:
    """在已打开的会话里取图（同工程前后对比必须用同一会话，避免重复打开导致版面差异）。"""
    r = bridge.invoke(sid, BODY, args={"view": VIEW}, timeout_ms=180_000)
    if not r.get("ok"):
        raise RuntimeError(json.dumps(r.get("error"), ensure_ascii=False)[:300])
    v = r["value"]
    raw = base64.b64decode(v["b64"])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    out_png.write_bytes(raw)
    return {"page": v["page"], "blobSize": v["blobSize"], "bytes": len(raw), "path": str(out_png)}


def render(project_path: str, out_png: Path) -> dict:
    sid = bridge.open_project(project_path)
    try:
        return render_in_session(sid, out_png)
    finally:
        bridge.close_session(sid)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("out")
    a = ap.parse_args()
    print(json.dumps(render(a.project, Path(a.out)), ensure_ascii=False))
