const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pg.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000);
try { await eda.dmt_EditorControl.zoomToAllPrimitives(); } catch (e) {}
await new Promise(r => setTimeout(r, 1000));
const blob = await eda.dmt_EditorControl.getCurrentRenderedAreaImage();
const b64 = await new Promise((resolve) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
  reader.onerror = () => resolve('');
  reader.readAsDataURL(blob);
});
return { page: pg.name, ctor: blob && blob.constructor && blob.constructor.name, size: blob && blob.size, b64len: b64.length, b64 };
