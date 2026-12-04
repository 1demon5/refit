const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
const out = { pcb: pcb.name };
async function n(k, fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); out[k] = Array.isArray(a) ? a.length : String(r); } catch (e) { out[k] = 'ERR ' + String(e && e.message || e).slice(0, 50); } }
await n('comp', () => eda.pcb_PrimitiveComponent.getAll());
await n('pad', () => eda.pcb_PrimitivePad.getAll());
await n('line', () => eda.pcb_PrimitiveLine.getAll());
await n('net', () => eda.pcb_Net.getAll ? eda.pcb_Net.getAll() : []);
return out;
