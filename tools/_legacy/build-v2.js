const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const res = { placed: 0, labels: 0, missP: [], missL: [], err: [] };

const LED = 'C9900015665';         // LED THT
const P = [
  ['U2', 'TLC555IDG4', 500, 1000], ['U3', 'TP4056', 500, 600],
  ['J1', 'TYPE-C', 180, 600], ['J2', 'XH2.54-2P', 820, 600],
  ['Q1', 'BC847C', 740, 1120], ['Q2', 'BC847C', 740, 1250],
  ['R1', 'RC0603FR-0710KP', 380, 1120], ['R2', 'CRCW0603220KJNEA', 500, 1120],
  ['R3', 'RC0603FR-0710KP', 860, 1120], ['R4', 'TC0350B1000T5F', 860, 1250],
  ['R13', 'ERA-3ARW122V', 700, 480], ['R14', 'ADD03K1001FT', 300, 720], ['R15', 'ADD03K1001FT', 300, 820],
  ['R16', 'TC0350B5101T5F', 420, 480], ['R17', 'TC0350B5101T5F', 500, 480],
  ['C1', 'GRM21BC8YA106ME11L', 620, 1000], ['C2', 'EEE-FK1H101GV', 980, 1120],
  ['C3', 'GRM21BC8YA106ME11L', 340, 480], ['C4', '2F01MC105X3M9D0', 940, 480],
  ['D9', 'LED', 180, 720], ['D10', 'LED', 180, 820]
];
for (let i = 1; i <= 8; i++) {
  P.push(['D' + i, 'LED', 200 + (i - 1) * 80, 1500]);
  P.push(['R' + (4 + i), 'SC0603F3900F2BNRH', 200 + (i - 1) * 80, 1400]);
}
for (const [d, name, x, y] of P) {
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: d });
  if (r && r.ok) res.placed++; else res.missP.push(d + ':' + ((r && r.error && r.error.message) || ''));
}

const DES = P.map(p => p[0]);
const geom = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0 || !c0.primitiveId) continue;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  geom[d] = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}
function pick(d, want) {
  const pins = geom[d] || [];
  const W = String(want).toUpperCase();
  let p = pins.find(x => (x.pinName || '').toUpperCase() === W);
  if (!p) p = pins.find(x => (x.pinName || '').toUpperCase().startsWith(W));
  if (!p) p = pins.find(x => String(x.pinNumber).toUpperCase() === W);
  return p;
}

const NET = {
  VBUS: [['J1','B9'],['J1','A9'],['U3','VCC'],['U3','CE'],['C3','1'],['R14','1'],['R15','1']],
  GND: [['J1','B12'],['J1','A12'],['J1','7'],['J1','8'],['U3','GND'],['U3','TEMP'],['U3','EP'],['R13','1'],['C3','2'],['C4','2'],['U2','GND'],['C1','2'],['C2','2'],['R4','2'],['R16','2'],['R17','2']],
  VBAT: [['U3','BAT'],['C4','1'],['J2','1'],['U2','VDD'],['U2','RESET'],['R1','1'],['Q1','C'],
         ['D1','1'],['D2','1'],['D3','1'],['D4','1'],['D5','1'],['D6','1'],['D7','1'],['D8','1']],
  N_DIS: [['U2','DISCH'],['R1','2'],['R2','1']],
  N_TIM: [['U2','TRIG'],['U2','THRES'],['R2','2'],['C1','1']],
  N_PWM: [['U2','OUT'],['R3','1']],
  N_F: [['R3','2'],['C2','1'],['Q1','B']],
  N_CTRL: [['Q1','E'],['Q2','B']],
  N_SINK: [['Q2','E'],['R4','1']],
  N_PROG: [['U3','PROG'],['R13','2']],
  N_CHG: [['U3','CHRG'],['D9','2']], N_CHGA: [['R14','2'],['D9','1']],
  N_STD: [['U3','STDBY'],['D10','2']], N_STDA: [['R15','2'],['D10','1']],
  N_CC1: [['J1','A5'],['R16','1']], N_CC2: [['J1','B5'],['R17','1']]
};
// 8 路 LED 支路
for (let i = 1; i <= 8; i++) NET['N_LK' + i] = [['Q2', 'C'], ['R' + (4 + i), '2']];
for (let i = 1; i <= 8; i++) NET['N_L' + i] = [['D' + i, '2'], ['R' + (4 + i), '1']];

for (const net of Object.keys(NET)) {
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { res.missL.push(d + '.' + want); continue; }
    const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
    if (r && r.ok) res.labels++; else res.err.push(net + '@' + d + '.' + want + ':' + ((r && r.error && r.error.message) || '').slice(0, 40));
  }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
const qPins = { Q1: (geom['Q1'] || []).map(p => p.pinNumber + '=' + p.pinName), Q2: (geom['Q2'] || []).map(p => p.pinNumber + '=' + p.pinName) };
return { res, qPins, count: DES.length };
