const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
async function n(fn) { try { const r = await fn(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); return Array.isArray(a) ? a.length : typeof a; } catch (e) { return 'ERR'; } }
out.comp = await n(() => eda.pcb_PrimitiveComponent.getAll());
out.pad = await n(() => eda.pcb_PrimitivePad.getAll());
out.line = await n(() => eda.pcb_PrimitiveLine.getAll());
try { out.layout = await eda.pcb_Document.autoLayout(); } catch (e) { out.layoutErr = String(e && e.message || e).slice(0, 80); }
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.saveErr = String(e && e.message || e).slice(0, 60); }
return out;
