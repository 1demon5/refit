const wants = [
  { k: 'R10K', v: '10kΩ' }, { k: 'R4K7', v: '4.7kΩ' }, { k: 'R220K', v: '220kΩ' },
  { k: 'R1K', v: '1kΩ' }, { k: 'R1K2', v: '1.2kΩ' },
  { k: 'C10N', v: '10nF' }, { k: 'C10U', v: '10uF' }, { k: 'C1U', v: '1uF' }
];
const out = {};
for (const w of wants) {
  const rec = { value: w.v, picked: null, candidates: [] };
  try {
    let list = await eda.lib_Device.searchByProperties({ value: w.v });
    list = Array.isArray(list) ? list : (list && list.value) || [];
    rec.candidates = list.slice(0, 5).map(d => d.name);
    for (const c of list.slice(0, 5)) {
      const r2 = await eda.lib_Device.search(c.name);
      const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
      if (hits.length) {
        const d = hits[0];
        rec.picked = { name: d.name, lib: d.libraryUuid, fp: d.footprintName, lcsc: d.supplierId };
        break;
      }
    }
  } catch (e) { rec.err = String(e && e.message || e); }
  out[w.k] = rec;
}
return out;
