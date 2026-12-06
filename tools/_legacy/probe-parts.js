const keys = ['TLC555', 'TP4056', 'TYPE-C', '1N4148', '10K', '100nF', '10uF', 'LED'];
const out = {};
for (const k of keys) {
  try {
    const r = await eda.lib_Device.search(k);
    const list = Array.isArray(r) ? r : (r && r.value) || [];
    out[k] = list.slice(0, 3).map(d => ({
      n: d.name, lcsc: d.supplierId, fp: d.footprintName, lib: d.libraryUuid
    }));
    out[k + '#count'] = list.length;
  } catch (e) { out[k] = 'ERR ' + String(e && e.message || e); }
}
return out;
