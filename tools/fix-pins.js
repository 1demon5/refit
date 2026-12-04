const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const TARGETS = [['U2','VDD','VBAT'],['U2','THRES','N_TIM'],['U3','CHRG','N_CHG'],['U3','PROG','N_PROG'],['J1','B12','GND'],['J1','B5','N_CC2']];
const out = { wires: 0, fail: [], detail: [] };

async function geomOf(des) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0) return [];
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  return Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}

for (const [des, pinName, net] of TARGETS) {
  const pins = await geomOf(des);
  const p = pins.find(x => (x.pinName || '').toUpperCase() === pinName.toUpperCase())
         || pins.find(x => String(x.pinNumber) === pinName);
  if (!p) { out.fail.push(des + '.' + pinName + ':nopin'); continue; }
  const L = 20;
  let dx = 0, dy = 0;
  if (p.side === 'left') dx = -L;
  else if (p.side === 'right') dx = L;
  else if (p.side === 'top') dy = L;
  else if (p.side === 'bottom') dy = -L;
  else dx = -L;
  const x2 = p.x + dx, y2 = p.y + dy;
  try {
    const r = await eda.sch_SourcePrimitiveWire.add({ ...identity, line: [[p.x, p.y], [x2, y2]], net });
    if (r && r.ok) { out.wires++; out.detail.push(net + '@' + des + '.' + pinName + ' -> [' + x2 + ',' + y2 + ']'); }
    else out.fail.push(net + ':' + ((r && r.error && r.error.message) || '').slice(0, 50));
  } catch (e) { out.fail.push(net + ':' + String(e && e.message || e).slice(0, 50)); }
}

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });
const drc = await eda.sch_Drc.check(false, false, true);
const arr = Array.isArray(drc) ? drc : [];
const sum = { total: arr.length, byType: {}, rules: {}, float: [] };
for (const it of arr) {
  sum.byType[it.type] = (sum.byType[it.type] || 0) + 1;
  sum.rules[it.rule] = (sum.rules[it.rule] || 0) + 1;
  if (it.rule === 'CHECKFLOATPIN') for (const p2 of it.primitives || []) sum.float.push((p2.designator || '?') + '.' + (p2.name || '?'));
}
return { out, drc: sum };
