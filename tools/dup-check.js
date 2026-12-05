const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const DES = ['U2','U3','J1','J2','Q1','Q2','R1','R2','R3','R4','R5','R6','R7','R8','R9','R10','R11','R12','R13','R14','R15','R16','R17','C1','C2','C3','C4','D1','D2','D3','D4','D5','D6','D7','D8','D9','D10'];
const idx = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0) continue;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  const pins = (Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : [])) || [];
  for (const p of pins) {
    const k = p.x + ',' + p.y;
    (idx[k] = idx[k] || []).push(d + '.' + p.pinNumber);
  }
}
const dups = Object.entries(idx).filter(([, v]) => v.length > 1).map(([k, v]) => k + ' -> ' + v.join('/'));
return { totalPins: Object.values(idx).reduce((a, b) => a + b.length, 0), dupCount: dups.length, dups: dups.slice(0, 15) };
