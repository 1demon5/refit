const out = {};
let info = null;
for (let i = 0; i < 15; i++) { try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {} if (info && info.uuid) break; await new Promise(r => setTimeout(r, 1000)); }
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
out.pcb = pcb && pcb.name;
try { await eda.dmt_EditorControl.openDocument(pcb.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000); out.ready = true; } catch (e) { out.e = String(e && e.message || e).slice(0, 40); }
async function n(k, fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); out[k] = Array.isArray(a) ? a.length : String(r); } catch (e) { out[k] = 'ERR ' + String(e && e.message || e).slice(0, 35); } }
await n('comp', () => eda.pcb_PrimitiveComponent.getAll());
await n('pad', () => eda.pcb_PrimitivePad.getAll());
await n('line', () => eda.pcb_PrimitiveLine.getAll());
return out;
