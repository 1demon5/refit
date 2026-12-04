const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = {};
for (const des of ['U3', 'J1', 'C3']) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const comp = g && g.ok ? g.value : g;
  const c0 = Array.isArray(comp) ? comp[0] : comp;
  const primId = c0 && c0.primitiveId;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: primId });
  const gv = geo && geo.ok ? geo.value : geo;
  const pins = Array.isArray(gv) ? gv : (gv && (gv.pins || gv));
  out[des] = {
    primId,
    geoKeys: gv && typeof gv === 'object' && !Array.isArray(gv) ? Object.keys(gv) : 'array',
    pinCount: Array.isArray(pins) ? pins.length : null,
    sample: Array.isArray(pins) ? pins.slice(0, 2) : pins
  };
}
return out;
