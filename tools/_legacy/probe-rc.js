const keys = ['10kΩ', '1kΩ', '4.7kΩ', '220kΩ', '1.2kΩ', '100nF', '10nF', '10uF', 'XH2.54-2P'];
const out = {};
for (const k of keys) {
  try {
    const r = await eda.lib_Device.search(k);
    const list = (Array.isArray(r) ? r : (r && r.value) || []).slice(0, 2);
    out[k] = list.map(d => `${d.name} [${d.supplierId}] ${d.footprintName}`);
  } catch (e) { out[k] = 'ERR ' + String(e && e.message || e); }
}
return out;
