const sUuid = await eda.dmt_Schematic.createSchematic('Board1');
if (!sUuid) throw new Error('createSchematic 返回 undefined');
const pUuid = await eda.dmt_Schematic.createSchematicPage(sUuid);
if (!pUuid) throw new Error('createSchematicPage 返回 undefined');
await eda.dmt_Project.waitForReady(undefined, 60000);
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const pInfos = await eda.dmt_Schematic.getAllSchematicPagesInfo();
return { sUuid, pUuid, sInfos, pInfos };
