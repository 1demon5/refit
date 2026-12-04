const out = {};
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
try { await eda.dmt_EditorControl.openDocument(pcb.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000); out.ready = true; } catch (e) { out.readyErr = String(e && e.message || e).slice(0, 50); }
try { out.preview = await eda.dmt_EditorControl.openPcb3DPreview(); } catch (e) { out.previewErr = String(e && e.message || e).slice(0, 60); }
await new Promise(r => setTimeout(r, 10000));
try { out.init = await eda.pcb_RayTracerEngine.init(); } catch (e) { out.initErr = String(e && e.message || e).slice(0, 60); }
await new Promise(r => setTimeout(r, 8000));
let blob = null;
try { blob = await eda.pcb_RayTracerEngine.exportImage(); } catch (e) { out.expErr = String(e && e.message || e).slice(0, 60); }
out.blobType = blob ? blob.constructor.name : 'null';
out.blobSize = blob ? blob.size : 0;
let b64 = '';
if (blob && blob.size) {
  b64 = await new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => resolve('');
    reader.readAsDataURL(blob);
  });
}
out.b64len = b64.length;
out.b64 = b64;
return out;
