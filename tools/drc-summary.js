const r = await eda.sch_Drc.check(false, false, true);
const arr = Array.isArray(r) ? r : [];
const out = { total: arr.length, rules: {}, float: [], attrGroups: 0 };
for (const it of arr) {
  out.rules[it.rule] = (out.rules[it.rule] || 0) + 1;
  if (it.rule === 'CHECKFLOATPIN') {
    for (const p of it.primitives || []) out.float.push((p.designator || '?') + '.' + (p.name || '?'));
  }
  if (it.rule === 'ATTRMATCHCODE') out.attrGroups += (it.primitives || []).length;
}
return out;
