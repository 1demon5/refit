const out = {};
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pg.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000);
// 原理图侧发起导入
try { out.schImp = await eda.sch_Document.importChanges({ force: true }); }
catch (e) { out.e1 = String(e && e.message || e).slice(0, 80); }
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.e2 = String(e && e.message || e).slice(0, 60); }
// 回到 PCB 数焊盘
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 20000);
async function c(n, fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); out[n] = Array.isArray(a) ? a.length : typeof a; } catch (e) { out[n] = 'ERR'; } }
await c('component', () => eda.pcb_PrimitiveComponent.getAll());
await c('pad', () => eda.pcb_PrimitivePad.getAll());
return out;
