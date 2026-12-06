const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { cc: null, placed: [], labels: 0, errs: [] };

// 1) 解析 5.1k
for (const v of ['5.1kΩ', '5.1k']) {
  if (out.cc) break;
  try {
    let list = await eda.lib_Device.searchByProperties({ value: v, itemsOfPage: 20 });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    for (const c of list.slice(0, 12)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (!hits.length) continue;
      const d = hits[0];
      if ((d.footprintName || '').startsWith('R0603')) { out.cc = { name: d.name, lcsc: d.supplierId, fp: d.footprintName }; break; }
    }
  } catch (e) { out.errs.push('cc:' + String(e && e.message || e)); }
}
if (!out.cc) throw new Error('5.1k 未解析');

// 2) 放置 CC 下拉
for (const [des, x, y] of [['R10', 300, 180], ['R11', 380, 180]]) {
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name: out.cc.name, x, y, designator: des });
  out.placed.push(des + ':' + (r && r.ok ? 'ok' : 'FAIL'));
}

// 3) 取几何
const DES = ['U1','U2','U3','J1','J2','R1','R2','R3','R4','R5','R6','R7','R8','R9','R10','R11','C1','C2','C3','C4','C5','D1','D2','D3'];
const geom = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0 || !c0.primitiveId) { out.errs.push(d + ':noid'); continue; }
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  geom[d] = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}

async function lab(net, p) {
  const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
  if (r && r.ok) out.labels++; else out.errs.push(net + ':' + (r && r.error && r.error.message));
}

// 4) Type-C 全部 VBUS/GND/屏蔽 接地，CC 单独成网
for (const p of geom['J1'] || []) {
  const n = (p.pinName || '').toUpperCase();
  if (n === 'VBUS') await lab('VBUS', p);
  else if (n === 'GND' || /^\d+$/.test(n)) await lab('GND', p);
  else if (n === 'CC1') await lab('N_CC1', p);
  else if (n === 'CC2') await lab('N_CC2', p);
}
// 5) CC 下拉电阻
const r10 = geom['R10'] || [], r11 = geom['R11'] || [];
const byNum = (arr, n) => arr.find(x => String(x.pinNumber) === String(n));
if (byNum(r10, 1)) await lab('N_CC1', byNum(r10, 1));
if (byNum(r10, 2)) await lab('GND', byNum(r10, 2));
if (byNum(r11, 1)) await lab('N_CC2', byNum(r11, 1));
if (byNum(r11, 2)) await lab('GND', byNum(r11, 2));

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return out;
