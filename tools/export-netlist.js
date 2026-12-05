const out = {};
let info = null;
for (let i = 0; i < 20; i++) { try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) {} if (info && info.uuid) break; await new Promise(r => setTimeout(r, 1000)); }
out.proj = info && info.friendlyName;
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
out.page = pg && pg.name;
try { await eda.dmt_EditorControl.openDocument(pg.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pg.uuid, 30000); out.ready = true; } catch (e) { out.e1 = String(e && e.message || e).slice(0, 60); }
try {
  const nl = await eda.sch_Netlist.getNetlist();
  out.len = (nl || '').length;
  out.netlist = nl || '';
} catch (e) { out.err = String(e && e.message || e).slice(0, 80); }
return out;
