const out = { tries: {} };
async function t(name, fn) {
  try { const r = await fn(); out.tries[name] = Array.isArray(r) ? { arr: r.length, first: r.slice(0,3) } : r; }
  catch (e) { out.tries[name] = 'ERR ' + String(e && e.message || e).slice(0, 70); }
}
await t('comp.getAll', () => eda.pcb_PrimitiveComponent.getAll());
await t('primitiveObject.getAll', () => eda.pcb_PrimitiveObject.getAll());
await t('obj.getAll', () => eda.pcb_Primitive.getAll());
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
await t('pcbInfo', () => eda.dmt_Pcb.getPcbInfo(pcb.uuid));
return out;
