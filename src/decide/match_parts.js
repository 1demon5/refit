// L2 候选料匹配 v2：按型号族检索 → 引脚功能签名 + 封装一致性打分
// 入参 __CLI__.args = { keyword, targetFootprint, targetPins:[{number,name}], limit }
// 说明：searchByProperties 以 footprintName 过滤会退化成关键词搜索（返回机械件/MOS），
//      故改用 lib_Device.search(keyword) 取型号族，再用 footprintName 字符串做硬比对。

const A = (__CLI__.args || {});
const KEY = A.keyword || '';
const TFP = A.targetFootprint || '';
const TARGET = A.targetPins || [];
const LIMIT = A.limit || 10;

const norm = s => String(s || '').toUpperCase().replace(/[\s_\-\/\(\)]/g, '');
const tgtSet = new Set(TARGET.map(p => norm(p.name)).filter(Boolean));
const tgtCount = TARGET.length;

const out = { keyword: KEY, targetFootprint: TFP, tgtCount, pool: 0, candidates: [], rejected: [], debug: [] };
if (!KEY) { out.debug.push('缺少 keyword'); return out; }

let list = [];
for (let attempt = 0; attempt < 6; attempt++) {
  try {
    const r = await eda.lib_Device.search(KEY);
    list = Array.isArray(r) ? r : (r && r.value) || [];
    if (list.length) break;
    out.debug.push('empty attempt ' + attempt);
  } catch (e) {
    out.debug.push('search ERR ' + String(e && e.message || e).slice(0, 40));
    await new Promise(r => setTimeout(r, 2000));
  }
}
out.pool = list.length;

async function pinsOf(dev) {
  try {
    const sym = dev.symbol;
    if (!sym || !sym.uuid) return [];
    const g = await eda.lib_Symbol.getGeometry(sym.uuid, sym.libraryUuid);
    const geo = g && g.ok ? g.value : g;
    return (geo && geo.pins) || [];
  } catch (e) { return []; }
}

for (const d of list.slice(0, 20)) {
  const pins = await pinsOf(d);
  const names = pins.map(p => norm(p.pinName || p.name)).filter(Boolean);
  const set = new Set(names);
  let inter = 0;
  for (const t of tgtSet) if (set.has(t)) inter++;
  const funcScore = tgtSet.size ? inter / tgtSet.size : 0;
  const pinCount = pins.length;
  const samePkg = (d.footprintName || '') === TFP;
  const row = {
    name: d.name, lcsc: d.supplierId || '', footprint: d.footprintName || '',
    pinCount, funcScore: Math.round(funcScore * 100) / 100, samePkg,
    missing: [...tgtSet].filter(t => !set.has(t)).length
  };
  out.debug.push(`${d.name}:pins=${pinCount},fp=${samePkg ? 'SAME' : 'diff'},func=${row.funcScore}`);

  if (pinCount && tgtCount && pinCount !== tgtCount) {
    out.rejected.push({ name: row.name, reason: `引脚数 ${pinCount} ≠ ${tgtCount}` });
    continue;
  }
  row.score = Math.round((row.funcScore * 0.5 + (samePkg ? 0.3 : 0) + 0.2) * 100) / 100;
  out.candidates.push(row);
}

out.candidates.sort((a, b) => b.score - a.score || Number(b.samePkg) - Number(a.samePkg) || b.funcScore - a.funcScore);
out.candidates = out.candidates.slice(0, LIMIT);
return out;
