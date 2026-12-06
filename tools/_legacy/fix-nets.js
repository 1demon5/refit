const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { moved: [], labels: {}, misses: [], pinNames: {} };

async function pidOf(des) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  return c0 && c0.primitiveId;
}
async function moveTo(des, name, x, y) {
  const id = await pidOf(des);
  if (!id) { out.moved.push(des + ':no-id'); return; }
  await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: id });
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
  out.moved.push(des + ':' + (r && r.ok ? 'ok' : 'FAIL'));
}
await moveTo('R8', 'ADD03K1001FT', 520, 240);
await moveTo('D2', 'LED', 640, 200);
await moveTo('R9', 'ADD03K1001FT', 520, 420);
await moveTo('D3', '1N4148', 720, 420);

const DES = ['U1','U2','U3','J1','J2','R1','R2','R3','R4','R5','R6','R7','R8','R9','C1','C2','C3','C4','C5','D1','D2','D3'];
const geom = {};
for (const d of DES) {
  const id = await pidOf(d);
  if (!id) continue;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: id });
  geom[d] = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}
for (const d of ['U1','U2','U3','J1','J2']) out.pinNames[d] = (geom[d] || []).map(p => p.pinNumber + '=' + p.pinName);

function pick(d, want) {
  const pins = geom[d] || [];
  const W = String(want).toUpperCase();
  let p = pins.find(x => (x.pinName || '').toUpperCase() === W);
  if (!p) p = pins.find(x => (x.pinName || '').toUpperCase().startsWith(W));
  if (!p) p = pins.find(x => String(x.pinNumber) === String(want));
  return p;
}
function pickBy(d, re) {
  return (geom[d] || []).find(x => re.test((x.pinName || '').toUpperCase()));
}

const NET = {
  N_CHG:  [['U3','CHRG'],['D2','2']],
  N_CHGA: [['R8','2'],['D2','1']],
  N_STD:  [['U3','STDBY'],['D3','1']],
  N_STDA: [['R9','2'],['D3','2']]
};
const extra = [
  ['VBAT', pickBy('U1', /^(VDD|VCC)/)], ['VBAT', pickBy('U2', /^(VDD|VCC)/)],
  ['VBAT', pickBy('U1', /^(RST|RESET)/)], ['VBAT', pickBy('U2', /^(RST|RESET)/)],
  ['N_CV', pickBy('U2', /^(CV|CONT|VC)$/)]
];

for (const net of Object.keys(NET)) {
  out.labels[net] = 0;
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { out.misses.push(d + '.' + want); continue; }
    const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
    if (r && r.ok) out.labels[net]++; else out.misses.push(d + '.' + want + ':' + (r && r.error && r.error.message));
  }
}
for (const [net, p] of extra) {
  if (!p) { out.misses.push('extra:' + net); continue; }
  const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
  out.labels[net + '@' + p.pinName] = r && r.ok ? 1 : String(r && r.error && r.error.message);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return out;
