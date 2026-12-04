const out = { steps: [] };
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [])[0];
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
out.ids = { schUuid: sch.uuid, pageUuid: pg.uuid, pcbUuid: pcb.uuid, board: pcb.parentBoardName };

// 关键：先让原理图成为活动文档，再导入
try { out.openSch = await eda.dmt_EditorControl.openDocument(pg.uuid); } catch (e) { out.e1 = String(e && e.message || e).slice(0, 60); }
try { out.readySch = await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000); } catch (e) { out.e2 = String(e && e.message || e).slice(0, 60); }
try { out.imp = await eda.pcb_Document.importChanges({ force: true }); } catch (e) { out.e3 = String(e && e.message || e).slice(0, 80); }
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.e4 = String(e && e.message || e).slice(0, 60); }
try {
  const a = await eda.pcb_PrimitiveComponent.getAll();
  out.count = Array.isArray(a) ? a.length : (a && a.ok ? (a.value || []).length : a);
} catch (e) { out.e5 = 'ERR'; }
return out;
