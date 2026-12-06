// Case D 夹具：Case B 板 + 8MHz 晶振 + 两颗负载电容（为「阻容重算」提供真实对象）
const LIB = '0819f05c4eef4c71ace90d822a990e87';

let _info = null;
for (let i = 0; i < 25; i++) { try { _info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {} if (_info && _info.uuid) break; await new Promise(r => setTimeout(r, 1000)); }
if (!_info || !_info.uuid) throw new Error('会话中没有打开的工程');
const pid = _info.uuid;
let _si = await eda.dmt_Schematic.getAllSchematicsInfo();
_si = Array.isArray(_si) ? _si : (_si && _si.value) || [];
const schName = _si[0].name;
const pagesInfo = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pageName = (Array.isArray(pagesInfo) ? pagesInfo : (pagesInfo && pagesInfo.value) || [])[0].name;
const identity = { projectId: pid, schematicName: schName, pageName };

const out = { placed: 0, failed: [], labels: 0, labelFail: [], parts: {} };

async function resolve(key, cands) {
  for (const c of cands) {
    let list = [];
    for (let i = 0; i < 5; i++) {
      try { const r = await eda.lib_Device.search(c); list = Array.isArray(r) ? r : (r && r.value) || []; } catch (e) {}
      if (list.length) break;
      await new Promise(r => setTimeout(r, 1000));
    }
    const hit = list.find(d => d.name === c) || list[0];
    if (hit) { out.parts[key] = { name: hit.name, fp: hit.footprintName, lcsc: hit.supplierId }; return hit.name; }
  }
  out.parts[key] = null; return null;
}

const P = {};
P.u1    = await resolve('u1',    ['CH32V203C8T6']);
P.c100n = await resolve('c100n', ['CL10B104KB8NNNC']);
P.c10u  = await resolve('c10u',  ['GRM21BC8YA106ME11L']);
P.r10k  = await resolve('r10k',  ['RC0603FR-0710KP']);
P.r1k   = await resolve('r1k',   ['ADD03K1001FT']);
P.led   = await resolve('led',   ['LED']);
P.hdr   = await resolve('hdr',   ['XH2.54-4P','PZ254V-11-04P']);
P.xtal  = await resolve('xtal',  ['X32258MSB4SI']);
P.c15p  = await resolve('c15p',  ['CL10C150JB8NNNC']);
if (!P.u1 || !P.xtal || !P.c15p) throw new Error('缺少关键料：' + JSON.stringify(out.parts));

const PLAN = [
  ['U1', P.u1,    450, 450],
  ['C1', P.c100n, 300, 640], ['C2', P.c100n, 370, 640], ['C3', P.c100n, 440, 640],
  ['C4', P.c10u,  510, 640], ['C5', P.c100n, 580, 640],
  ['R1', P.r10k,  650, 640], ['R2', P.r10k,  720, 640], ['R3', P.r1k,  800, 640],
  ['D1', P.led,   800, 260],
  ['Y1', P.xtal,  300, 260],
  ['C6', P.c15p,  240, 340], ['C7', P.c15p,  360, 340],
];
if (P.hdr) PLAN.push(['J1', P.hdr, 700, 260]);

const geom = {};
for (const [des, name, x, y] of PLAN) {
  if (!name) { out.failed.push(des + ':no-part'); continue; }
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
  if (!r || !r.ok) { out.failed.push(des + ':add-fail'); continue; }
  const g = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: r.value.primitiveId });
  geom[des] = (Array.isArray(g) ? g : (g && g.ok ? g.value : [])) || [];
  out.placed++;
}

function pick(d, want) {
  const pins = geom[d] || [];
  const W = String(want).toUpperCase();
  return pins.find(x => String(x.pinNumber).toUpperCase() === W)
      || pins.find(x => (x.pinName || '').toUpperCase() === W)
      || pins.find(x => (x.pinName || '').toUpperCase().startsWith(W));
}

// 晶振端子：排除名字里带 GND/NC 的脚，取前两个
const yPins = (geom['Y1'] || []).slice().sort((a, b) => Number(a.pinNumber) - Number(b.pinNumber));
const terms = yPins.filter(p => !/GND|NC/i.test(p.pinName || '')).slice(0, 2);
out.xtalPins = yPins.map(p => p.pinNumber + ':' + p.pinName);
out.xtalTerminals = terms.map(p => p.pinNumber + ':' + p.pinName);
if (terms.length < 2) throw new Error('晶振端子识别失败：' + JSON.stringify(out.xtalPins));

const NET = {
  V33:    [['U1','1'],['U1','9'],['U1','24'],['U1','36'],['U1','48'],['C1','1'],['C2','1'],['C3','1'],['C4','1'],['R1','1']],
  GND:    [['U1','8'],['U1','23'],['U1','35'],['U1','47'],['C1','2'],['C2','2'],['C3','2'],['C4','2'],['C5','2'],['R2','2'],['D1','2']],
  N_RST:  [['U1','7'],['R1','2'],['C5','1']],
  N_BOOT: [['U1','44'],['R2','1']],
  N_LED:  [['U1','10'],['R3','1']],
  N_LEDA: [['R3','2'],['D1','1']],
  // 晶振两脚 + 负载电容
  XTAL_IN:  [['U1','5'], ['Y1', terms[0].pinNumber], ['C6','1']],
  XTAL_OUT: [['U1','6'], ['Y1', terms[1].pinNumber], ['C7','1']],
};
// 晶振外壳脚（GND）接地
for (const p of yPins) if (/GND/i.test(p.pinName || '')) NET.GND.push(['Y1', p.pinNumber]);
NET.GND.push(['C6','2'], ['C7','2']);
if (P.hdr) {
  NET.V33.push(['J1','1']); NET.GND.push(['J1','2']);
  NET.N_SWDIO = [['U1','34'],['J1','3']];
  NET.N_SWCLK = [['U1','37'],['J1','4']];
}

for (const net of Object.keys(NET)) {
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { out.labelFail.push(d + '.' + want + '(无此脚)'); continue; }
    const L = 25;
    let dx = -L, dy = 0;
    if (p.side === 'right') { dx = L; }
    else if (p.side === 'top') { dx = 0; dy = L; }
    else if (p.side === 'bottom') { dx = 0; dy = -L; }
    const r = await eda.sch_SourcePrimitiveWire.add({ ...identity, line: [[p.x, p.y], [p.x + dx, p.y + dy]], net });
    if (r && r.ok) out.labels++;
    else out.labelFail.push(net + '@' + d + '.' + want + ':' + ((r && r.error && r.error.message) || '').slice(0, 40));
  }
}

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
out.netCount = Object.keys(NET).length;
return out;
