const out = {};
let pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
pcbs = Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [];
out.before = pcbs.map(p => p.name);
if (!pcbs.length) {
  const nb = await eda.dmt_Pcb.createPcb('PCB1');
  out.created = !!nb;
  await eda.dmt_Project.waitForReady(undefined, 30000);
  pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
  pcbs = Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [];
}
out.pcbs = pcbs.map(p => ({ name: p.name, uuid: p.uuid }));
const pcb = pcbs[0];
if (!pcb) throw new Error('无 PCB 文档');
try {
  await eda.dmt_EditorControl.openDocument(pcb.uuid);
  out.ready = await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
} catch (e) { out.openErr = String(e && e.message || e); }

try {
  const r = await eda.PCB_Document.importChanges({ uuid: pcb.uuid, force: true });
  out.imported = r;
} catch (e) { out.impErr = String(e && e.message || e); }

try {
  const all = await eda.pcb_PrimitiveComponent.getAll();
  const arr = Array.isArray(all) ? all : (all && all.value) || [];
  out.compCount = arr.length;
  out.sample = arr.slice(0, 3).map(c => (c.designator || c.name || '?'));
} catch (e) { out.cntErr = String(e && e.message || e).slice(0, 80); }
return out;
