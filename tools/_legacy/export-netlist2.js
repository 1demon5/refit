const out = { tries: [] };
let info = null;
for (let i = 0; i < 20; i++) { try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {} if (info && info.uuid) break; await new Promise(r => setTimeout(r, 1000)); }
out.proj = info && info.friendlyName;
try { await eda.dmt_Project.waitForReady(info.uuid, 30000); out.ready = true; } catch (e) { out.e0 = String(e && e.message || e).slice(0, 50); }
// 尝试 1：直接取
try { const nl1 = await eda.sch_Netlist.getNetlist(); out.tries.push('direct:' + (nl1 || '').length); if ((nl1 || '').length > 100) { out.netlist = nl1; out.len = nl1.length; return out; } } catch (e) { out.tries.push('direct ERR ' + String(e && e.message || e).slice(0, 40)); }
// 尝试 2：打开图页后再取
const sInfos = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(sInfos) ? sInfos : (sInfos && sInfos.value) || [])[0];
out.sch = sch && sch.name;
const pg = sch && sch.page && sch.page[0];
out.page = pg && pg.name;
if (pg) {
  try { await eda.dmt_EditorControl.openDocument(pg.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000); out.opened = true; } catch (e) { out.e1 = String(e && e.message || e).slice(0, 50); }
  try { const nl2 = await eda.sch_Netlist.getNetlist(); out.tries.push('afterOpen:' + (nl2 || '').length); out.netlist = nl2 || ''; out.len = (nl2 || '').length; } catch (e) { out.tries.push('afterOpen ERR ' + String(e && e.message || e).slice(0, 40)); }
}
return out;
