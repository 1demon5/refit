const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const log = [];

// 1) 删掉错放的 NE555
try {
  const r = await eda.sch_SourcePrimitiveComponent.remove({ ...identity, designator: 'U1' });
  log.push('remove U1: ' + JSON.stringify(r));
} catch (e) { log.push('remove U1 ERR: ' + String(e && e.message || e)); }

// 2) 解析 100uF（用于 CV 平滑）
let c100 = null;
for (const v of ['100uF', '100µF']) {
  if (c100) break;
  try {
    let list = await eda.lib_Device.searchByProperties({ value: v, itemsOfPage: 20 });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    for (const c of list.slice(0, 12)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (!hits.length) continue;
      const d = hits[0];
      const fp = d.footprintName || '';
      if (fp.startsWith('C0805') || fp.startsWith('CAP-SMD')) { c100 = { name: d.name, fp, lcsc: d.supplierId }; break; }
    }
  } catch (e) { log.push('100uF ERR ' + String(e && e.message || e)); }
}
log.push('100uF -> ' + JSON.stringify(c100));
if (!c100) throw new Error('100uF 未解析到，终止放置');

// 3) 全器件表
const P = [
  ['U1', 'TLC555IDG4', 200, 700], ['U2', 'TLC555IDG4', 600, 700],
  ['U3', 'TP4056', 600, 300],
  ['J1', 'TYPE-C', 200, 300], ['J2', 'XH2.54-2P', 420, 120],
  ['R1', 'RC0603FR-0710KP', 100, 800], ['R2', 'CRCW0603220KJNEA', 760, 800],
  ['R3', 'RC0603FR-0710KP', 500, 800], ['R4', 'SCR0603F4K7', 700, 620],
  ['R5', 'RC0603FR-0710KP', 420, 620], ['R6', 'ADD03K1001FT', 760, 620],
  ['R7', 'ERA-3ARW122V', 700, 200], ['R8', 'ADD03K1001FT', 500, 200],
  ['R9', 'ADD03K1001FT', 500, 380],
  ['C1', c100.name, 300, 800], ['C2', 'CSA0603X7R103K251JT', 560, 700],
  ['C3', 'GRM21BC8YA106ME11L', 300, 620], ['C4', 'GRM21BC8YA106ME11L', 300, 200],
  ['C5', '2F01MC105X3M9D0', 380, 300],
  ['D1', 'LED', 760, 480], ['D2', 'LED', 600, 120], ['D3', '1N4148', 700, 480]
];
const placed = [];
for (const [d, name, x, y] of P) {
  try {
    const r = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name, x, y, designator: d });
    placed.push({ d, name, ok: !!(r && r.ok), pid: r && r.value && r.value.primitiveId, err: r && r.error && r.error.message });
  } catch (e) { placed.push({ d, name, ok: false, err: String(e && e.message || e) }); }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return { identity, c100, placed, log };
