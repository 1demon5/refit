const out = {};
for (const path of ['sch_Drc', 'SCH_Drc', 'dmt_Drc']) {
  if (out.found) break;
  try {
    const obj = eda[path];
    if (obj && typeof obj.check === 'function') {
      out.found = path;
      const r = await obj.check(false, false, true);
      out.drc = Array.isArray(r) ? { count: r.length, items: r.slice(0, 12) } : r;
    } else { out[path] = typeof obj; }
  } catch (e) { out[path] = 'ERR ' + String(e && e.message || e); }
}
return out;
