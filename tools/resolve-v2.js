const wants = [
  { k: 'BC847C', v: 'BC847C', fp: 'SOT-23' },
  { k: 'R390', v: '390Ω', fp: 'R0603' },
  { k: 'R68', v: '68Ω', fp: 'R0603' }
];
const out = {};
for (const w of wants) {
  const rec = { tried: [] };
  try {
    let list = await eda.lib_Device.searchByProperties({ value: w.v, itemsOfPage: 20 });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    if (!list.length) { const s = await eda.lib_Device.search(w.v); list = (Array.isArray(s) ? s : (s && s.value) || []).map(d => ({ name: d.name })); }
    for (const c of list.slice(0, 12)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (!hits.length) continue;
      const d = hits[0];
      rec.tried.push(d.name + '|' + (d.footprintName || ''));
      if ((d.footprintName || '').toUpperCase().includes(w.fp.slice(0, 3))) {
        rec.picked = { name: d.name, fp: d.footprintName, lcsc: d.supplierId };
        break;
      }
    }
  } catch (e) { rec.err = String(e && e.message || e); }
  out[w.k] = rec;
}
return out;
