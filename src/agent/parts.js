// 从 EDA 器件库取「型号 → 引脚表」，用于扩充型号库
// 入参 __CLI__.args = { keyword, lcsc, limit }
// 出参 { parts: [{name, footprint, lcsc, pinCount, pins:[{n,name}]}], debug }
//
// 只做取数，不做判断。取不到就说取不到，不返回半个引脚表。

const A = (__CLI__.args || {});
const KEY = String(A.keyword || '').trim();
const LCSC = String(A.lcsc || '').trim();
const LIMIT = A.limit || 5;

const out = { keyword: KEY, lcsc: LCSC, parts: [], debug: [] };

async function pinsOf(dev) {
  try {
    const sym = dev.symbol;
    if (!sym || !sym.uuid) return [];
    const g = await eda.lib_Symbol.getGeometry(sym.uuid, sym.libraryUuid);
    const geo = g && g.ok ? g.value : g;
    const pins = (geo && geo.pins) || [];
    return pins.map(p => ({
      n: String(p.pinNumber != null ? p.pinNumber : p.number),
      name: String(p.pinName || p.name || '')
    }));
  } catch (e) {
    out.debug.push('pins ERR ' + String(e && e.message || e).slice(0, 60));
    return [];
  }
}

let list = [];
if (LCSC) {
  try {
    const r = await eda.lib_Device.getByLcscIds([LCSC]);
    list = Array.isArray(r) ? r : (r && r.value) || [];
  } catch (e) {
    out.debug.push('getByLcscIds ERR ' + String(e && e.message || e).slice(0, 60));
  }
}
if (!list.length && KEY) {
  for (let i = 0; i < 4; i++) {
    try {
      const r = await eda.lib_Device.search(KEY);
      list = Array.isArray(r) ? r : (r && r.value) || [];
      if (list.length) break;
    } catch (e) {
      out.debug.push('search ERR ' + String(e && e.message || e).slice(0, 60));
    }
    await new Promise(r => setTimeout(r, 1500));
  }
}
out.pool = list.length;

for (const d of list.slice(0, LIMIT)) {
  const pins = await pinsOf(d);
  if (!pins.length) {
    out.debug.push(`${d.name || '?'}: 取不到引脚几何，跳过`);
    continue;
  }
  out.parts.push({
    name: d.name || '',
    footprint: d.footprintName || '',
    lcsc: d.supplierId || d.lcscId || LCSC || '',
    pinCount: pins.length,
    pins
  });
}

if (!out.parts.length) {
  out.note = '器件库里没取到带引脚几何的器件（库里没有，或符号未加载）';
}
return out;
