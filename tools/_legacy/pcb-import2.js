const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
for (const ns of ['pcb_Document', 'PCB_Document']) {
  try {
    const o = eda[ns];
    if (o && typeof o.importChanges === 'function') {
      out.ns = ns;
      out.imported = await o.importChanges({ uuid: pcb.uuid, force: true });
      break;
    } else out[ns] = typeof o;
  } catch (e) { out[ns] = 'ERR ' + String(e && e.message || e).slice(0, 60); }
}
try {
  const all = await eda.pcb_PrimitiveComponent.getAll();
  const arr = Array.isArray(all) ? all : (all && all.value) || [];
  out.compCount = arr.length;
  out.sample = arr.slice(0, 5).map(c => c.designator || c.name || '?');
} catch (e) { out.cntErr = String(e && e.message || e).slice(0, 80); }
return out;
