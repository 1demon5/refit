// BREATH555v5：A3 图页 + 间距硬约束（相邻引脚距离 ≥ 40，避免标签吸附误连）
const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { page: null, placed: 0, nudged: [], failed: [], labels: 0, labelFail: [], clearance: 40 };

// 1) 图页改 A3
try {
  const r = await eda.dmt_Schematic.modifySchematicPageTitleBlock({
    titleBlockData: { 'Page Size': { value: 'A3' } }
  });
  out.page = r && r.ok ? 'A3 ok' : JSON.stringify(r && r.error || r);
} catch (e) { out.page = 'ERR ' + String(e && e.message || e).slice(0, 60); }

const R10K = 'RC0603FR-0710KP', R220K = 'CRCW0603220KJNEA', R100 = 'TC0350B1000T5F',
      R1K2 = 'ERA-3ARW122V', R1K = 'ADD03K1001FT', R51K = 'TC0350B5101T5F',
      R390 = 'SC0603F3900F2BNRH', C10U = 'GRM21BC8YA106ME11L', C100U = 'EEE-FK1H101GV',
      C1U = '2F01MC105X3M9D0', LED = 'LED', NPN = 'BC847C';
const LIST = [
  ['U2','TLC555IDG4'],['U3','TP4056'],['J1','TYPE-C'],['J2','XH2.54-2P'],['Q1',NPN],['Q2',NPN],
  ['R1',R10K],['R2',R220K],['R3',R10K],['R4',R100],['R13',R1K2],['R14',R1K],
  ['R15',R1K],['R16',R51K],['R17',R51K],['C1',C10U],['C2',C100U],['C3',C10U],
  ['C4',C1U],['D1',LED],['D2',LED],['D3',LED],['D4',LED],['D5',LED],
  ['D6',LED],['D7',LED],['D8',LED],['D9',LED],['D10',LED],['R5',R390],
  ['R6',R390],['R7',R390],['R8',R390],['R9',R390],['R10',R390],['R11',R390],['R12',R390]
];

const pinIndex = [];
const geom = {};
const CLEAR = out.clearance;
function tooClose(x, y) {
  return pinIndex.some(q => Math.abs(q.x - x) < CLEAR && Math.abs(q.y - y) < CLEAR);
}

const OFFS = [[0,0],[0,50],[0,-50],[55,0],[-55,0],[55,50],[-55,50],[0,100],[0,-100],[110,0],[-110,0],[0,150]];

for (let i = 0; i < LIST.length; i++) {
  const [des, name] = LIST[i];
  const bx = 320 + (i % 6) * 200;
  const by = 880 - Math.floor(i / 6) * 120;
  let done = false;
  for (let a = 0; a < OFFS.length && !done; a++) {
    const x = bx + OFFS[a][0], y = by + OFFS[a][1];
    if (x < 300 || y < 150 || y > 900) continue;
    const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
    if (!r || !r.ok) continue;
    const primId = r.value.primitiveId;
    const g = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: primId });
    const pins = (Array.isArray(g) ? g : (g && g.ok ? g.value : [])) || [];
    if (pins.some(p => tooClose(p.x, p.y))) {
      await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: primId });
      continue;
    }
    for (const p of pins) pinIndex.push({ x: p.x, y: p.y, ref: des + '.' + p.pinNumber });
    geom[des] = pins;
    out.placed++;
    if (a > 0) out.nudged.push(des + '#' + a);
    done = true;
  }
  if (!done) out.failed.push(des);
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
  GND: [['J1','B12'],['J1','A12'],['J1','7'],['J1','8'],['U3','GND'],['U3','TEMP'],['U3','EP'],['R13','1'],['C3','2'],['C4','2'],['U2','GND'],['C1','2'],['C2','2'],['R4','2'],['R16','2'],['R17','2'],['J2','2'],['J2','3'],['J2','4']],
  VBAT: [['U3','BAT'],['C4','1'],['J2','1'],['U2','VDD'],['U2','RESET'],['R1','1'],['Q1','C'],
         ['D1','1'],['D2','1'],['D3','1'],['D4','1'],['D5','1'],['D6','1'],['D7','1'],['D8','1']],
  N_DIS: [['U2','DISCH'],['R1','2'],['R2','1']],
  N_TIM: [['U2','TRIG'],['U2','THRES'],['R2','2'],['C1','1']],
  N_PWM: [['U2','OUT'],['R3','1']],
  N_F: [['R3','2'],['C2','1'],['Q1','B']],
  N_CTRL: [['Q1','E'],['Q2','B']],
  N_SINK: [['Q2','E'],['R4','1']],
  N_LK: [['Q2','C'],['R5','2'],['R6','2'],['R7','2'],['R8','2'],['R9','2'],['R10','2'],['R11','2'],['R12','2']],
  N_PROG: [['U3','PROG'],['R13','2']],
  N_CHG: [['U3','CHRG'],['D9','2']], N_CHGA: [['R14','2'],['D9','1']],
  N_STD: [['U3','STDBY'],['D10','2']], N_STDA: [['R15','2'],['D10','1']],
  N_CC1: [['J1','A5'],['R16','1']], N_CC2: [['J1','B5'],['R17','1']]
};
for (let i = 1; i <= 8; i++) NET['N_L' + i] = [['D' + i, '2'], ['R' + (4 + i), '1']];

for (const net of Object.keys(NET)) {
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { out.labelFail.push(d + '.' + want); continue; }
    const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
    if (r && r.ok) out.labels++; else out.labelFail.push(net + '@' + d + '.' + want);
  }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
out.netCount = Object.keys(NET).length;
out.pinCount = pinIndex.length;
return out;
