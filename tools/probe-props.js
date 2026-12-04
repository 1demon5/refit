const tries = [
  { label: 'val:10k', props: { value: '10kΩ' } },
  { label: 'val:10k+fp:R0603', props: { value: '10kΩ', footprintName: 'R0603' } },
  { label: 'val:100nF', props: { value: '100nF' } },
  { label: 'val:100nF+fp:C0603', props: { value: '100nF', footprintName: 'C0603' } }
];
const out = {};
for (const t of tries) {
  try {
    const r = await eda.lib_Device.searchByProperties(t.props);
    const list = (Array.isArray(r) ? r : (r && r.value) || []).slice(0, 4);
    out[t.label] = list.map(d => `${d.name}|${d.supplierId}|${d.footprintName}`);
  } catch (e) { out[t.label] = 'ERR ' + String(e && e.message || e); }
}
return out;
