const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
try { await eda.dmt_EditorControl.openDocument(pcb.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000); out.ready = true; } catch (e) { out.readyErr = String(e && e.message || e).slice(0, 40); }
try { out.layout = await eda.pcb_Document.autoLayout(); } catch (e) { out.layoutErr = String(e && e.message || e).slice(0, 90); }
await new Promise(r => setTimeout(r, 3000));
try { out.saved = await eda.pcb_Document.save(); } catch (e) { out.saveErr = String(e && e.message || e).slice(0, 50); }
try { out.status = await eda.pcb_Document.getAutoJobStatus(); } catch (e) { out.statusErr = String(e && e.message || e).slice(0, 50); }
return out;
