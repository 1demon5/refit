const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const schName = sInfos[0].name;
const out = { tries: [] };
const T = [['P1','U3','PROG','N_PROG'],['P1','J1','A5','N_CC1']];
for (const [page, d, want, net] of T) {
  const identity = { projectId: pid, schematicName: schName, pageName: page };
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  const pins = (Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : [])) || [];
  const p = pins.find(x => (x.pinName || '').toUpperCase() === want) || pins.find(x => String(x.pinNumber) === want) || pins.find(x => (x.pinName || '').toUpperCase().startsWith(want));
  if (!p) { out.tries.push(d + '.' + want + ' NO PIN; names=' + pins.map(x => x.pinNumber + ':' + x.pinName).join('|')); continue; }
  const near = pins.filter(x => x !== p && Math.abs(x.x - p.x) < 40 && Math.abs(x.y - p.y) < 40).map(x => x.pinNumber + ':' + x.pinName + '@' + x.x + ',' + x.y);
  const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
  out.tries.push(`${d}.${want}@${p.x},${p.y} res=${JSON.stringify(r && (r.error ? r.error.message : 'ok'))} near=${near.join('/')}`);
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
return out;
