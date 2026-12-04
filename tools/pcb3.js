const out = {};
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [])[0];
out.sch = { name: sch.name, uuid: sch.uuid };
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
try { out.imported = await eda.pcb_Document.importChanges({ uuid: sch.uuid, force: true }); }
catch (e) { out.impErr = String(e && e.message || e).slice(0, 80); }
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.saveErr = String(e && e.message || e).slice(0, 60); }
for (const k of ['pcb_PrimitiveComponent']) {
  try { const a = await eda[k].getAll(); out[k] = Array.isArray(a) ? a.length : (a && a.ok ? (a.value||[]).length : a); }
  catch (e) { out[k] = 'ERR'; }
}
return out;
