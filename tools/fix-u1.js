const LIB = '0819f05c4eef4c71ace90d822a990e87';
const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };

const rm = await eda.sch_SourcePrimitiveComponent.remove({ ...identity, primitiveId: 'f598ebf817256e98' });
const add = await eda.sch_SourcePrimitiveComponent.add({
  ...identity, libraryUuid: LIB, name: 'TLC555IDG4', x: 200, y: 700, designator: 'U1'
});
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return { rm: rm && { ok: rm.ok, err: rm.error }, add: add && { ok: add.ok, v: add.value, err: add.error } };
