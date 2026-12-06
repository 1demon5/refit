const out = {};
try {
  const c = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });
  out.consistent = c && c.ok ? 'ok' : c;
} catch (e) { out.consistent = 'ERR ' + String(e && e.message || e); }

try {
  const r = await eda.SCH_Drc.check(false, false, true);
  out.drc = Array.isArray(r) ? { count: r.length, items: r.slice(0, 10) } : r;
} catch (e) { out.drc = 'ERR ' + String(e && e.message || e); }
return out;
