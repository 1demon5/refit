const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
out.pcb = pcb && pcb.name;
async function n(k, fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); out[k] = Array.isArray(a) ? a.length : String(r); } catch (e) { out[k] = 'ERR ' + String(e && e.message || e).slice(0, 40); } }
await n('comp', () => eda.pcb_PrimitiveComponent.getAll());
await n('pad', () => eda.pcb_PrimitivePad.getAll());
try { out.layout = await eda.pcb_Document.autoLayout(); } catch (e) { out.layoutErr = String(e && e.message || e).slice(0, 90); }
return out;
