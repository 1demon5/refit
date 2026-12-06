const out = { tries: [] };
const variants = [
  ['Size-obj', { titleBlockData: { Size: { value: 'A3', showValue: false, showTitle: false } } }],
  ['PageSize-obj2', { titleBlockData: { 'Page Size': { value: 'A3', showValue: false, showTitle: false } } }],
  ['WidthHeight', { titleBlockData: { Width: { value: '420' }, Height: { value: '297' } } }]
];
for (const [name, opt] of variants) {
  try { const r = await eda.dmt_Schematic.modifySchematicPageTitleBlock(opt); out.tries.push(name + ':' + JSON.stringify(r && r.error || 'ok')); }
  catch (e) { out.tries.push(name + ':ERR ' + String(e && e.message || e).slice(0, 60)); }
  const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  const p0 = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
  out.tries.push('  -> now ' + JSON.stringify(p0.titleBlockData['Page Size']));
}
return out;
