// Case F 夹具：CH32V203C8T6 + 一条真实 I2C1 总线（上拉 + EEPROM）
// 目的：给 A7「拓扑语义等价」提供真实对象——总线挂载关系与上拉归属必须能被读出并比对。
//
// 总线结构（这是 A7 要验的东西）：
//   I2C1_SCL : U1.PB6(42) + U2.SCL(6) + R4(4.7k 上拉到 V33)
//   I2C1_SDA : U1.PB7(43) + U2.SDA(5) + R5(4.7k 上拉到 V33)
//   U2 AT24C02 : A0/A1/A2/WP 接地（地址 0x50，写保护关闭）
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

const out = { placed: 0, failed: [], labels: 0, labelFail: [], resolved: {} };

async function resolve(key, cands) {
  for (const c of cands) {
    let list = [];
    for (let i = 0; i < 5; i++) {
      try { const r = await eda.lib_Device.search(c); list = Array.isArray(r) ? r : (r && r.value) || []; } catch (e) {}
      if (list.length) break;
      await new Promise(r => setTimeout(r, 1200));
    }
    // 必须精确命中型号，避免拿到别的封装/别的料
    const hit = list.find(d => d.name === c);
    if (hit) { out.resolved[key] = { name: hit.name, fp: hit.footprintName, lcsc: hit.supplierId }; return hit.name; }
  }
  out.resolved[key] = null;
  return null;
}

const P = {};
P.u1 = await resolve('u1', ['CH32V203C8T6']);
P.eeprom = await resolve('eeprom', ['AT24C02']);
P.c100n = await resolve('c100n', ['CL10B104KB8NNNC', 'CC0603KRX7R9BB104', 'CL10B104KO8NNNC']);
P.r47k = await resolve('r47k', ['AST034K7J', 'RC0603FR-074K7L', 'AC0603FR-074K7L']);
P.r10k = await resolve('r10k', ['RC0603FR-0710KP']);
if (!P.u1) throw new Error('CH32V203C8T6 不在库中');
if (!P.eeprom) throw new Error('AT24C02 不在库中');
if (!P.r47k) throw new Error('4.7k 0603 不在库中');

// 布局：MCU 居中偏下，从设备在左上，上拉在其右侧
const PLAN = [
  ['U1', P.u1,    470, 430],
  ['U2', P.eeprom, 300, 200],
  ['R4', P.r47k,  600, 200],
  ['R5', P.r47k,  670, 200],
  ['C1', P.c100n, 300, 620],
  ['C2', P.c100n, 370, 620],
  ['C6', P.c100n, 440, 200],
  ['R1', P.r10k,  510, 620],
  ['R2', P.r10k,  580, 620],
];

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

// 全按脚号连接（MCU 引脚名带 AF 后缀，按名匹配不可靠）
const NET = {
  V33: [['U1','1'],['U1','9'],['U1','24'],['U1','36'],['U1','48'],
        ['C1','1'],['C2','1'],['C6','1'],['R1','1'],
        ['U2','8'], ['R4','1'],['R5','1']],
  GND: [['U1','8'],['U1','23'],['U1','35'],['U1','47'],
        ['C1','2'],['C2','2'],['C6','2'],['R2','2'],
        ['U2','1'],['U2','2'],['U2','3'],['U2','4'],['U2','7']],
  N_RST:   [['U1','7'],['R1','2']],
  N_BOOT:  [['U1','44'],['R2','1']],
  // 总线：主控 PB6/PB7 + 从设备 + 上拉
  I2C1_SCL: [['U1','42'],['U2','6'],['R4','2']],
  I2C1_SDA: [['U1','43'],['U2','5'],['R5','2']],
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
    else out.labelFail.push(net + '@' + d + '.' + want + ':' + ((r && r.error && r.error.message) || '').slice(0, 40));
  }
}

await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
out.netCount = Object.keys(NET).length;
out.pinTotal = Object.values(geom).reduce((a, b) => a + b.length, 0);
out.pinNames = {};
for (const d of ['U1','U2','R4','R5']) out.pinNames[d] = (geom[d] || []).map(x => x.pinNumber + ':' + x.pinName);
return out;
