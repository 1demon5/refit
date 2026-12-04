const proj = await eda.dmt_Project.getCurrentProjectInfo();
const projectId = proj.uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const schematicName = sInfos[0].name;
const pageName = sInfos[0].page[0].name;
const identity = { projectId, schematicName, pageName };

const res = await eda.sch_SourcePrimitiveComponent.add({
  ...identity,
  libraryUuid: '0819f05c4eef4c71ace90d822a990e87',
  name: 'NE555',
  x: 200,
  y: 150,
  designator: 'U1'
});
if (!res.ok) throw new Error(`${res.error.code}: ${res.error.message}`);

const persisted = await eda.sch_SourceDocument.waitForPersistReady({ projectId });
const persistedOk = persisted && persisted.ok;

let comps = null, err = null;
try {
  const g = await eda.sch_SourcePrimitiveComponent.get(identity);
  comps = g && g.ok ? g.value : g;
} catch (e) { err = String(e && e.message || e); }

return { identity, added: res.value, persisted: persistedOk, compCount: Array.isArray(comps) ? comps.length : null, comps, err };
