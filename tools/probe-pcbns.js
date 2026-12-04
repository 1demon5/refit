const keys = Object.keys(eda).filter(k => k.toLowerCase().includes('pcb')).sort();
const out = { keys };
try {
  const a = await eda.pcb_PrimitiveComponent.getAll({});
  out.getAll = Array.isArray(a) ? { n: a.length } : (a && a.ok ? { n: (a.value || []).length } : a);
} catch (e) { out.e1 = String(e && e.message || e).slice(0, 60); }
return out;
