const out = { tries: [] };
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [])[0];
const pg = sch.page[0];
try { await eda.dmt_EditorControl.openDocument(pg.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 20000); out.opened = true; } catch (e) { out.openErr = String(e && e.message || e).slice(0, 50); }
const variants = [
  ['plain', { titleBlockData: { 'Page Size': 'A3' } }],
  ['obj-value', { titleBlockData: { 'Page Size': { value: 'A3' } } }],
  ['size-key', { titleBlockData: { Size: 'A3' } }],
  ['with-id', { schematicUuid: sch.uuid, pageName: pg.name, titleBlockData: { 'Page Size': 'A3' } }]
];
for (const [name, opt] of variants) {
  try { const r = await eda.dmt_Schematic.modifySchematicPageTitleBlock(opt); out.tries.push(name + ':OK ' + JSON.stringify(r && r.ok)); }
  catch (e) { out.tries.push(name + ':ERR ' + String(e && e.message || e).slice(0, 40)); }
}
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const p0 = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
out.now = p0 && p0.titleBlockData && p0.titleBlockData['Page Size'];
return out;
