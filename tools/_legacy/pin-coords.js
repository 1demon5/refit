const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const WANT = { U3: ['TEMP','GND','VCC','CE','PROG','CHRG','STDBY','BAT','EP'], J1: ['B9','B12','B5','A5'], U2: ['THRES','VDD','CONT'] };
const out = {};
for (const d of Object.keys(WANT)) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  const pins = (Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : [])) || [];
  out[d] = pins.map(p => `${p.pinNumber}:${p.pinName}@${p.x},${p.y}`).filter(s => WANT[d].some(w => s.split(':')[1].startsWith(w)));
}
return out;
