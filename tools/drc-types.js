const r = await eda.sch_Drc.check(false, false, true);
const arr = Array.isArray(r) ? r : [];
const byType = {}, pair = {};
for (const it of arr) {
  byType[it.type] = (byType[it.type] || 0) + 1;
  pair[it.type + '/' + it.rule] = (pair[it.type + '/' + it.rule] || 0) + 1;
}
const floatPins = [];
for (const it of arr) if (it.rule === 'CHECKFLOATPIN') for (const p of it.primitives || []) {
  floatPins.push((p.designator || '?') + '.' + (p.name || '?') + '@' + (p.primitiveId || '').slice(-4));
}
return { total: arr.length, byType, pair, floatPins };
