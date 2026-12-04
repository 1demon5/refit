const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = { pins: {}, dups: [] };
const all = {};
for (const d of ['J1', 'R10', 'R11', 'C5', 'J2', 'C4']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0 || !c0.primitiveId) { out.pins[d] = 'noid'; continue; }
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  const pins = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
  out.pins[d] = pins.map(p => `${p.pinNumber}:${p.pinName}@${p.x},${p.y}`);
  for (const p of pins) {
    const k = p.x + ',' + p.y;
    (all[k] = all[k] || []).push(d + '.' + p.pinNumber);
  }
}
for (const k of Object.keys(all)) if (all[k].length > 1) out.dups.push(k + ' -> ' + all[k].join('/'));
return out;
