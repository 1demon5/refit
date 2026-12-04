const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
async function c(name, fn) {
  try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : null); out[name] = Array.isArray(a) ? a.length : (a === null ? 'null' : typeof a); }
  catch (e) { out[name] = 'ERR ' + String(e && e.message || e).slice(0, 40); }
}
await c('component', () => eda.pcb_PrimitiveComponent.getAll());
await c('pad', () => eda.pcb_PrimitivePad.getAll());
await c('line', () => eda.pcb_PrimitiveLine.getAll());
await c('via', () => eda.pcb_PrimitiveVia.getAll());
await c('string', () => eda.pcb_PrimitiveString.getAll());
await c('net', () => eda.pcb_Net.getAll());
const boards = await eda.dmt_Board.getAllBoardsInfo();
out.boards = (Array.isArray(boards) ? boards : []).map(b => b.name);
return out;
