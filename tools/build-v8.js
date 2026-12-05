// BREATH555v8：三页分区（充电 / 555+驱动 / LED 阵列），引脚间距硬约束 ≥40
const LIB = '0819f05c4eef4c71ace90d822a990e87';
let _info = null;
for (let i = 0; i < 25; i++) { try { _info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {} if (_info && _info.uuid) break; await new Promise(r => setTimeout(r, 1000)); }
if (!_info || !_info.uuid) throw new Error('会话中没有打开的工程');
const pid = _info.uuid;
let _si = await eda.dmt_Schematic.getAllSchematicsInfo();
_si = Array.isArray(_si) ? _si : (_si && _si.value) || [];
if (!_si.length) {
  try { await eda.dmt_Schematic.createSchematic('Board1'); } catch (e) {}
  await eda.dmt_Project.waitForReady(undefined, 30000);
  _si = await eda.dmt_Schematic.getAllSchematicsInfo();
  _si = Array.isArray(_si) ? _si : (_si && _si.value) || [];
}
const sInfos = _si;
const schName = sInfos[0].name;
const pagesInfo = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pageList = (Array.isArray(pagesInfo) ? pagesInfo : (pagesInfo && pagesInfo.value) || []).map(p => p.name);
// 确保三个图页存在（幂等）
let _pg = pageList.slice();
for (let k = 0; _pg.length < 3; k++) {
  try { await eda.dmt_Schematic.createSchematicPage(sInfos[0].uuid); } catch (e) {}
  await eda.dmt_Project.waitForReady(undefined, 20000);
  const _p = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  _pg = (Array.isArray(_p) ? _p : (_p && _p.value) || []).map(p => p.name);
  if (k > 5) break;
}
const out = { pages: pageList, placed: 0, nudged: [], failed: [], labels: 0, labelFail: [] };

const R10K = 'RC0603FR-0710KP', R220K = 'CRCW0603220KJNEA', R100 = 'TC0350B1000T5F',
      R1K2 = 'ERA-3ARW122V', R1K = 'ADD03K1001FT', R51K = 'TC0350B5101T5F',
      R390 = 'SC0603F3900F2BNRH', C10U = 'GRM21BC8YA106ME11L', C100U = 'EEE-FK1H101GV',
      C1U = '2F01MC105X3M9D0', LED = 'LED', NPN = 'BC847C';

// [位号, 型号, 页, 列, 行]
const PLAN = [];
const P1 = [['J1','TYPE-C',0,0],['U3','TP4056',1,0],['J2','XH2.54-2P',2,0],['R13',R1K2,3,0],
            ['C3',C10U,0,1],['C4',C1U,1,1],['R14',R1K,2,1],['R15',R1K,3,1],
            ['D9',LED,0,2],['D10',LED,1,2],['R16',R51K,2,2],['R17',R51K,3,2]];
const P2 = [['U2','TLC555IDG4',0,0],['R1',R10K,1,0],['R2',R220K,2,0],
            ['C1',C10U,0,1],['C2',C100U,1,1],['R3',R10K,2,1],
            ['Q1',NPN,0,2],['Q2',NPN,1,2],['R4',R100,2,2]];
const P3 = [];
for (let i = 0; i < 8; i++) P3.push(['D' + (i + 1), LED, i % 4, Math.floor(i / 4)]);          // 0..1 行
for (let i = 0; i < 8; i++) P3.push(['R' + (i + 5), R390, i % 4, 2 + Math.floor(i / 4)]);     // 2..3 行

const pageOf = {};
for (const [d, m, c, r] of P1) { PLAN.push([d, m, 'P1', 300 + c * 160, 600 - r * 150]); pageOf[d] = 'P1'; }
for (const [d, m, c, r] of P2) { PLAN.push([d, m, 'P2', 340 + c * 180, 560 - r * 160]); pageOf[d] = 'P2'; }
for (const [d, m, c, r] of P3) { PLAN.push([d, m, 'P3', 300 + c * 160, 600 - r * 150]); pageOf[d] = 'P3'; }

const CLEAR = 40;
const pinIndex = {};   // page -> [{x,y,ref}]
const geom = {};       // "page/des" -> pins

function tooClose(page, x, y) {
  const arr = pinIndex[page] || [];
  return arr.some(q => Math.abs(q.x - x) < CLEAR && Math.abs(q.y - y) < CLEAR);
}

const OFFS = [[0,0],[0,50],[0,-50],[60,0],[-60,0],[60,50],[-60,50],[0,100],[0,-100]];

for (const [des, name, page, bx, by] of PLAN) {
  const identity = { projectId: pid, schematicName: schName, pageName: page };
  let done = false;
  for (let a = 0; a < OFFS.length && !done; a++) {
    const x = bx + OFFS[a][0], y = by + OFFS[a][1];
    if (x < 290 || x > 870 || y < 140 || y > 610) continue;
    const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
    if (!r || !r.ok) continue;
    const primId = r.value.primitiveId;
    const g = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: primId });
    const pins = (Array.isArray(g) ? g : (g && g.ok ? g.value : [])) || [];
    if (pins.some(p => tooClose(page, p.x, p.y))) {
      await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: primId });
      continue;
    }
    pinIndex[page] = pinIndex[page] || [];
    for (const p of pins) pinIndex[page].push({ x: p.x, y: p.y, ref: des + '.' + p.pinNumber });
    geom[page + '/' + des] = pins;
    out.placed++;
    if (a > 0) out.nudged.push(des + '(' + page + ')#' + a);
    done = true;
  }
  if (!done) out.failed.push(des + '(' + page + ')');
}

function pick(page, d, want) {
  const pins = geom[page + '/' + d] || [];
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
    const page = pageOf[d];
    if (!page) { out.labelFail.push(d + ':no-page'); continue; }
    const p = pick(page, d, want);
    if (!p) { out.labelFail.push(d + '.' + want); continue; }
    const identity = { projectId: pid, schematicName: schName, pageName: page };
    const L = 25;
    let dx = 0, dy = 0;
    if (p.side === 'left') dx = -L;
    else if (p.side === 'right') dx = L;
    else if (p.side === 'top') dy = L;
    else if (p.side === 'bottom') dy = -L;
    else dx = -L;
    const r = await eda.sch_SourcePrimitiveWire.add({ ...identity, line: [[p.x, p.y], [p.x + dx, p.y + dy]], net });
    if (r && r.ok) out.labels++; else out.labelFail.push(net + '@' + d + '.' + want + ':' + ((r && r.error && r.error.message) || '').slice(0, 40));
  }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
out.netCount = Object.keys(NET).length;
out.totalPins = Object.values(pinIndex).reduce((a, b) => a + b.length, 0);
return out;
