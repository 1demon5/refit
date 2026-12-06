const out = { steps: [] };
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
out.pcb = pcb && pcb.name;
try { out.open = await eda.dmt_EditorControl.openDocument(pcb.uuid); } catch (e) { out.openErr = String(e && e.message || e).slice(0, 50); }
try { out.ready = await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000); } catch (e) { out.readyErr = String(e && e.message || e).slice(0, 50); }
async function n(k, fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); out[k] = Array.isArray(a) ? a.length : String(r); } catch (e) { out[k] = 'ERR ' + String(e && e.message || e).slice(0, 40); } }
await n('comp', () => eda.pcb_PrimitiveComponent.getAll());
await n('pad', () => eda.pcb_PrimitivePad.getAll());
return out;
