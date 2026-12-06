const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
out.pcb = { name: pcb.name, uuid: pcb.uuid };
await eda.dmt_EditorControl.openDocument(pcb.uuid);
out.ready = await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
try { out.imported = await eda.pcb_Document.importChanges({ uuid: pcb.uuid, force: true }); } catch (e) { out.impErr = String(e && e.message || e).slice(0, 80); }
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.saveErr = String(e && e.message || e).slice(0, 80); }
try {
  const all = await eda.pcb_PrimitiveComponent.getAll();
  const arr = Array.isArray(all) ? all : (all && all.value) || [];
  out.compCount = arr.length;
  out.sample = arr.slice(0, 5).map(c => c.designator || c.name || '?');
} catch (e) { out.cntErr = String(e && e.message || e).slice(0, 80); }
return out;
