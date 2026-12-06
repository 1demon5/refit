const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };
const out = {};

async function swap(des, newName, x, y) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: des });
  const comp = g && g.ok ? g.value : g;
  const id = comp && (comp.primitiveId || (Array.isArray(comp) && comp[0] && comp[0].primitiveId));
  if (!id) { out[des] = { err: 'no primitiveId', got: comp }; return; }
  const rm = await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: id });
  const add = await eda.sch_SourcePrimitiveComponent.add({ ...identity, libraryUuid: LIB, name: newName, x, y, designator: des });
  out[des] = { id, rmOk: rm && rm.ok, addOk: add && add.ok, err: (add && add.error) || (rm && rm.error) };
}

await swap('C1', 'GRM21BC8YA106ME11L', 300, 800);
await swap('C3', 'EEE-FK1H101GV', 300, 620);
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return out;
