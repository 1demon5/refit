const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { r220: null, steps: [], errs: [] };

// 1) 解析 220 欧
for (const v of ['220Ω', '220R']) {
  if (out.r220) break;
  try {
    let list = await eda.lib_Device.searchByProperties({ value: v, itemsOfPage: 20 });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    for (const c of list.slice(0, 12)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (!hits.length) continue;
      const d = hits[0];
      if ((d.footprintName || '').startsWith('R0603')) { out.r220 = { name: d.name, lcsc: d.supplierId, fp: d.footprintName }; break; }
    }
  } catch (e) { out.errs.push('220:' + String(e && e.message || e)); }
}
if (!out.r220) throw new Error('220Ω 未解析');

async function pidOf(des) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  return c0 && c0.primitiveId;
}
async function pins(des) {
  const id = await pidOf(des);
  if (!id) return [];
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: id });
  return Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}

// 2) R6 换 220Ω：删除后原位重放，旧标签坐标不变即自动续接
const id6 = await pidOf('R6');
await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: id6 });
const a6 = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name: out.r220.name, x: 760, y: 620, designator: 'R6' });
out.steps.push('R6->220Ω:' + (a6 && a6.ok ? 'ok' : 'FAIL'));

// 3) R11 挪到空白区再打 CC2 标签
const id11 = await pidOf('R11');
await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: id11 });
const a11 = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name: 'TC0350B5101T5F', x: 950, y: 250, designator: 'R11' });
out.steps.push('R11 move:' + (a11 && a11.ok ? 'ok' : 'FAIL'));

const p11 = await pins('R11');
const byNum = (arr, n) => arr.find(x => String(x.pinNumber) === String(n));
for (const [net, n] of [['N_CC2', 1], ['GND', 2]]) {
  const p = byNum(p11, n);
  if (!p) { out.errs.push('R11.' + n + ' no pin'); continue; }
  const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
  out.steps.push('label ' + net + '@R11.' + n + ':' + (r && r.ok ? 'ok' : (r && r.error && r.error.message)));
}

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return out;
