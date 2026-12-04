const out = {};
const keys = ['NE555', 'TP4056', 'TLC555'];
for (const k of keys) {
  try {
    const r = await eda.lib_Device.search(k);
    const list = Array.isArray(r) ? r : (r && r.value) || [];
    out[k] = { count: list.length, first: list[0] || null, sampleKeys: list[0] ? Object.keys(list[0]) : [] };
  } catch (e) {
    out[k] = { err: String(e && e.message || e) };
  }
}
return out;
