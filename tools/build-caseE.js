// Case E 夹具：Micro-USB 供电小板（J1 + C1 + D1 + R3），用于「接口换代」验证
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

const out = { placed: 0, failed: [], labels: 0, labelFail: [], parts: {}, pins: {} };

async function resolve(key, cands) {
  for (const c of cands) {
    let list = [];
    for (let i = 0; i < 5; i++) {
      try { const r = await eda.lib_Device.search(c); list = Array.isArray(r) ? r : (r && r.value) || []; } catch (e) {}
      if (list.length) break;
      await new Promise(r => setTimeout(r, 900));
    }
    const hit = list.find(d => d.name === c) || list[0];
    if (hit) { out.parts[key] = { name: hit.name, fp: hit.footprintName, lcsc: hit.supplierId }; return hit.name; }
  }
  out.parts[key] = null; return null;
}

const P = {};
P.usb   = await resolve('usb',   ['MICRO5P', 'USB-MICRO5PIN-SMT', 'MicroUSB-5PIN']);
P.c1u   = await resolve('c1u',   ['GRM21BC8YA106ME11L']);
P.led   = await resolve('led',   ['LED']);
P.r1k   = await resolve('r1k',   ['ADD03K1001FT']);
P.typec = await resolve('typec', ['Type-C-16P', 'TYPE-C-16PIN', 'TYPEC-16P']);
if (!P.usb || !P.typec) throw new Error('缺少关键料：' + JSON.stringify(out.parts));

const PLAN = [
  ['J1', P.usb,  300, 480],
  ['C1', P.c1u,  500, 620],
  ['D1', P.led,  620, 300],
  ['R3', P.r1k,  520, 300],
];
const geom = {};
for (const [des, name, x, y] of PLAN) {
  const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: des });
  if (!r || !r.ok) { out.failed.push(des + ':add-fail'); continue; }
  const g = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: r.value.primitiveId });
  geom[des] = (Array.isArray(g) ? g : (g && g.ok ? g.value : [])) || [];
  out.placed++;
}
out.pins.J1 = (geom['J1'] || []).map(p => p.pinNumber + ':' + p.pinName);

function pick(d, want) {
  const pins = geom[d] || [];
  const W = String(want).toUpperCase();
  return pins.find(x => String(x.pinNumber).toUpperCase() === W)
      || pins.find(x => (x.pinName || '').toUpperCase() === W)
      || pins.find(x => (x.pinName || '').toUpperCase().startsWith(W));
}

// Micro-USB 5P 标准脚序：1 VBUS / 2 D- / 3 D+ / 4 ID / 5 GND
const NET = {
  VBUS:   [['J1','1'], ['C1','1'], ['R3','1']],
  GND:    [['J1','5'], ['C1','2'], ['D1','2']],
  USB_DN: [['J1','2']],
  USB_DP: [['J1','3']],
  N_LED:  [['R3','2'], ['D1','1']],
};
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
    else out.labelFail.push(net + '@' + d + '.' + want);
  }
}

// 探 Type-C 的脚名（放在远处、读完即删），用于编写换代映射
let typecPins = null;
const tp = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name: P.typec, x: 700, y: 520, designator: 'JTMP' });
if (tp && tp.ok) {
  const g = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: tp.value.primitiveId });
  const ps = (Array.isArray(g) ? g : (g && g.ok ? g.value : [])) || [];
  typecPins = ps.map(p => p.pinNumber + ':' + p.pinName);
  await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: tp.value.primitiveId });
}
out.typecPins = typecPins;

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
out.netCount = Object.keys(NET).length;
return out;
