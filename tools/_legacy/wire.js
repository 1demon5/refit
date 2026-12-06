const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };

const DES = ['U1','U2','U3','J1','J2','R1','R2','R3','R4','R5','R6','R7','R8','R9','C1','C2','C3','C4','C5','D1','D2','D3'];
const geom = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0 || !c0.primitiveId) continue;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  geom[d] = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : null) || [];
}

const NET = {
  VBUS: [['J1','VBUS'],['U3','VCC'],['U3','CE'],['C4','1'],['R8','1'],['R9','1']],
  GND:  [['J1','GND'],['U3','GND'],['U3','TEMP'],['U3','EP'],['R7','1'],['C4','2'],['C5','2'],['C1','2'],['C2','2'],['C3','2'],['U1','GND'],['U2','GND'],['D1','2']],
  VBAT: [['U3','BAT'],['C5','1'],['J2','1'],['U1','VCC'],['U1','RST'],['U2','VCC'],['U2','RST'],['R1','1'],['R3','1']],
  N_U1D:[['U1','DIS'],['R1','2'],['R2','1']],
  N_U1T:[['U1','TRIG'],['U1','THR'],['R2','2'],['C1','1']],
  N_U2D:[['U2','DIS'],['R3','2'],['R4','1']],
  N_U2T:[['U2','TRIG'],['U2','THR'],['R4','2'],['C2','1']],
  N_CV: [['U2','CV'],['C3','1'],['R5','2']],
  N_MOD:[['U1','OUT'],['R5','1']],
  N_LED:[['U2','OUT'],['R6','1']],
  N_LEDA:[['R6','2'],['D1','1']],
  N_PROG:[['U3','PROG'],['R7','2']],
  N_CHG:[['U3','CHRG'],['R8','2'],['D2','1']],
  N_STD:[['U3','STDBY'],['R9','2'],['D3','1']]
};

function pick(d, want) {
  const pins = geom[d] || [];
  let p = pins.find(x => (x.pinName || '').toUpperCase() === want.toUpperCase());
  if (!p) p = pins.find(x => (x.pinName || '').toUpperCase().startsWith(want.toUpperCase()));
  if (!p) p = pins.find(x => String(x.pinNumber) === String(want));
  return p;
}

const coordMap = {};
const misses = [], collisions = [], labeled = {};
for (const net of Object.keys(NET)) {
  labeled[net] = 0;
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { misses.push(d + '.' + want); continue; }
    const key = p.x + ',' + p.y;
    if (coordMap[key] && coordMap[key] !== net) collisions.push(key + ' ' + coordMap[key] + '/' + net);
    coordMap[key] = net;
    const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
    if (r && r.ok) labeled[net]++;
    else misses.push(d + '.' + want + ' LABELFAIL ' + (r && r.error && r.error.message));
  }
}

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });

const pinMap = {};
for (const d of ['D1','D2','D3','J2']) pinMap[d] = (geom[d] || []).map(p => p.pinNumber + '=' + p.pinName);

return { labeled, misses, collisions, pinMap };
