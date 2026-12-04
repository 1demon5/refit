const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pg.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000);
try { await eda.dmt_EditorControl.zoomToAllPrimitives(); } catch (e) {}
await new Promise(r => setTimeout(r, 800));
try {
  const img = await eda.dmt_EditorControl.getCurrentRenderedAreaImage();
  return { page: pg.name, type: typeof img, keys: img && typeof img === 'object' ? Object.keys(img) : null, data: img };
} catch (e) { return { err: String(e && e.message || e).slice(0, 100) }; }
