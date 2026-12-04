const r = await eda.lib_Device.searchByProperties({ value: '100Ω', itemsOfPage: 20 });
const list = Array.isArray(r) ? r : (r && r.value) || [];
const tried = [];
for (const c of list.slice(0, 12)) {
  const r2 = await eda.lib_Device.search(c.name);
  const hits = (Array.isArray(r2) ? r2 : (r2 && r2.value) || []).filter(d => d.name === c.name);
  if (!hits.length) continue;
  tried.push(hits[0].name + '|' + hits[0].footprintName);
  if ((hits[0].footprintName || '').startsWith('R0603')) return { picked: { name: hits[0].name, fp: hits[0].footprintName, lcsc: hits[0].supplierId }, tried };
}
return { picked: null, tried };
