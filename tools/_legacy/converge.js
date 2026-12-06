const pid = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const identity = { projectId: pid, schematicName: sInfos[0].name, pageName: sInfos[0].page[0].name };

const DES = ['U1','U2','U3','J1','J2','R1','R2','R3','R4','R5','R6','R7','R8','R9','R10','R11','C1','C2','C3','C4','C5','D1','D2','D3'];
const geom = {};
for (const d of DES) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: d });
  const c = g && g.ok ? g.value : g;
  const c0 = Array.isArray(c) ? c[0] : c;
  if (!c0 || !c0.primitiveId) continue;
  const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: c0.primitiveId });
  geom[d] = Array.isArray(geo) ? geo : (geo && geo.ok ? geo.value : []) || [];
}

const NET = {
  VBUS: [['J1','B9'],['J1','A9'],['U3','VCC'],['U3','CE'],['C4','1'],['R8','1'],['R9','1']],
  GND: [['J1','B12'],['J1','A12'],['J1','7'],['J1','8'],['U3','GND'],['U3','TEMP'],['U3','EP'],['R7','1'],['R10','2'],['R11','2'],['C1','2'],['C2','2'],['C3','2'],['C4','2'],['C5','2'],['U1','GND'],['U2','GND'],['D1','2'],['J2','2'],['J2','3'],['J2','4']],
  VBAT: [['U3','BAT'],['C5','1'],['J2','1'],['U1','VDD'],['U1','RESET'],['U2','VDD'],['U2','RESET'],['R1','1'],['R3','1']],
  N_U1D: [['U1','DISCH'],['R1','2'],['R2','1']],
  N_U1T: [['U1','TRIG'],['U1','THRES'],['R2','2'],['C1','1']],
  N_U2D: [['U2','DISCH'],['R3','2'],['R4','1']],
  N_U2T: [['U2','TRIG'],['U2','THRES'],['R4','2'],['C2','1']],
  N_CV: [['U2','CONT'],['C3','1'],['R5','2']],
  N_MOD: [['U1','OUT'],['R5','1']],
  N_LED: [['U2','OUT'],['R6','1']],
  N_LEDA: [['R6','2'],['D1','1']],
  N_PROG: [['U3','PROG'],['R7','2']],
  N_CHG: [['U3','CHRG'],['D2','2']],
  N_CHGA: [['R8','2'],['D2','1']],
  N_STD: [['U3','STDBY'],['D3','1']],
  N_STDA: [['R9','2'],['D3','2']],
  N_CC1: [['J1','A5'],['R10','1']],
  N_CC2: [['J1','B5'],['R11','1']]
};

function pick(d, want) {
  const pins = geom[d] || [];
  const W = String(want).toUpperCase();
  let p = pins.find(x => (x.pinName || '').toUpperCase() === W);
  if (!p) p = pins.find(x => (x.pinName || '').toUpperCase().startsWith(W));
  if (!p) p = pins.find(x => String(x.pinNumber).toUpperCase() === W);
  return p;
}

const res = { ok: 0, dup: 0, miss: [], fail: [] };
for (const net of Object.keys(NET)) {
  for (const [d, want] of NET[net]) {
    const p = pick(d, want);
    if (!p) { res.miss.push(d + '.' + want); continue; }
    const r = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net, x: p.x, y: p.y });
    if (r && r.ok) res.ok++;
    else {
      const m = (r && r.error && r.error.message) || '';
      if (/已存在|重复|相等|same/i.test(m)) res.dup++;
      else res.fail.push(net + '@' + d + '.' + want + ' -> ' + m.slice(0, 60));
    }
  }
}
await eda.sch_SourceDocument.waitForPersistReady({ projectId: pid });
await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 });

const drc = await eda.sch_Drc.check(false, false, true);
const arr = Array.isArray(drc) ? drc : [];
const sum = { total: arr.length, rules: {}, float: [] };
for (const it of arr) {
  sum.rules[it.rule] = (sum.rules[it.rule] || 0) + 1;
  if (it.rule === 'CHECKFLOATPIN') for (const p of it.primitives || []) sum.float.push((p.designator || '?') + '.' + (p.name || '?'));
}
return { res, drc: sum, failSample: res.fail.slice(0, 6) };
