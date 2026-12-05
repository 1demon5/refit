const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [])[0];
for (let i = 0; i < 2; i++) { try { await eda.dmt_Schematic.createSchematicPage(sch.uuid); } catch (e) {} }
await eda.dmt_Project.waitForReady(undefined, 30000);
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const arr = Array.isArray(pages) ? pages : (pages && pages.value) || [];
return { pages: arr.map(p => p.name), sch: sch.name };
