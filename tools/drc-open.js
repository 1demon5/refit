const out = {};
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const page = Array.isArray(pages) ? pages[0] : (pages && pages.value && pages.value[0]);
out.pageUuid = page && page.uuid;

try {
  const od = await eda.dmt_EditorControl.openDocument(page.uuid);
  out.open = od && od.ok ? 'ok' : od;
} catch (e) { out.open = 'ERR ' + String(e && e.message || e); }

try {
  const wd = await eda.dmt_EditorControl.waitForDocumentReady(page.uuid, 30000);
  out.ready = wd;
} catch (e) { out.ready = 'ERR ' + String(e && e.message || e); }

try {
  const c = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });
  out.consistent = c && c.ok ? 'ok' : c;
} catch (e) { out.consistent = 'ERR ' + String(e && e.message || e); }

try {
  const r = await eda.sch_Drc.check(false, false, true);
  out.drc = Array.isArray(r) ? { count: r.length, items: r.slice(0, 12) } : r;
} catch (e) { out.drc = 'ERR ' + String(e && e.message || e); }
return out;
