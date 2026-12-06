// 幂等自举：任何工程都能变成「一张原理图 + 至少一个图页」的状态
// 说明：createSchematic / createSchematicPage 成功也会返回 undefined，
//      不能用返回值判失败，必须回读工程树。
const info = await eda.dmt_Project.getCurrentProjectInfo();
if (!info || !info.uuid) throw new Error('会话中没有打开的工程');
await eda.dmt_Project.waitForReady(info.uuid, 60000);

let sInfos = [];
for (let i = 0; i < 20; i++) {
  const r = await eda.dmt_Schematic.getAllSchematicsInfo();
  sInfos = Array.isArray(r) ? r : (r && r.value) || [];
  if (sInfos.length && sInfos[0].page && sInfos[0].page.length) break;
  if (!sInfos.length) { try { await eda.dmt_Schematic.createSchematic('Board1'); } catch (e) {} }
  else if (!sInfos[0].page || !sInfos[0].page.length) {
    try { await eda.dmt_Schematic.createSchematicPage(sInfos[0].uuid); } catch (e) {}
  }
  await new Promise(r => setTimeout(r, 1500));
}
sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
sInfos = Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [];
return {
  project: info.friendlyName,
  schematics: sInfos.map(s => ({ name: s.name, pages: (s.page || []).map(p => p.name) }))
};
