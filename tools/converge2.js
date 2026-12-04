const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { moved: [], labels: 0, errs: [] };

async function pidOf(des) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  return c0 && c0.primitiveId;
}
const MOVES = [['C2', 'CSA0603X7R103K251JT', 460, 660], ['D2', 'LED', 880, 200], ['R6', 'GR0603F220RT5G00', 880, 620]];
for (const [des, name, x, y] of MOVES) {
  const id = await pidOf(des);
  await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: id });
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
  out.moved.push(des + ':' + (r && r.ok ? 'ok' : 'FAIL'));
}

const NETS = [['C2', 1, 'N_U2T'], ['C2', 2, 'GND'], ['D2', 1, 'N_CHGA'], ['D2', 2, 'N_CHG'], ['R6', 1, 'N_LED'], ['R6', 2, 'N_LEDA']];
for (const [des, pn, net] of NETS) {
  const id = await pidOf(des);
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: id });
  const pins = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
  const p = pins.find(x => String(x.pinNumber) === String(pn));
  if (!p) { out.errs.push(des + '.' + pn + ' nopin'); continue; }
  const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
  if (r && r.ok) out.labels++; else out.errs.push(net + '@' + des + '.' + pn + ':' + ((r && r.error && r.error.message) || '').slice(0, 50));
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });
const drc = await eda.sch_Drc.check(false, false, true);
const arr = Array.isArray(drc) ? drc : [];
const sum = { total: arr.length, rules: {}, float: [] };
for (const it of arr) {
  sum.rules[it.rule] = (sum.rules[it.rule] || 0) + 1;
  if (it.rule === 'CHECKFLOATPIN') for (const p of it.primitives || []) sum.float.push((p.designator || '?') + '.' + (p.name || '?'));
}
return { out, drc: sum };
