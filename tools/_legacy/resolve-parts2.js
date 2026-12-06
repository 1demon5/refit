const wants = [
  { k: 'R10K', v: '10kΩ', pre: 'R0603' }, { k: 'R4K7', v: '4.7kΩ', pre: 'R0603' },
  { k: 'R220K', v: '220kΩ', pre: 'R0603' }, { k: 'R1K', v: '1kΩ', pre: 'R0603' },
  { k: 'R1K2', v: '1.2kΩ', pre: 'R0603' },
  { k: 'C10N', v: '10nF', pre: 'C0603' }, { k: 'C10U', v: '10uF', pre: 'C0805' },
  { k: 'C1U', v: '1uF', pre: 'C0603' }
];
const out = {};
for (const w of wants) {
  const rec = { tried: [], picked: null };
  try {
    let list = await eda.lib_Device.searchByProperties({ value: w.v, itemsOfPage: 20 });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    for (const c of list.slice(0, 12)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (!hits.length) continue;
      const d = hits[0];
      rec.tried.push(d.footprintName);
      if ((d.footprintName || '').startsWith(w.pre)) {
        rec.picked = { name: d.name, lib: d.libraryUuid, fp: d.footprintName, lcsc: d.supplierId };
        break;
      }
    }
  } catch (e) { rec.err = String(e && e.message || e); }
  out[w.k] = rec;
}
return out;
