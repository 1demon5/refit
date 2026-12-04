const out = { tries: [] };
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcb = (Array.isArray(pcbs) ? pcbs : (pcbs && pcbs.value) || [])[0];
const boards = await eda.dmt_Board.getAllBoardsInfo();
const board = (Array.isArray(boards) ? boards : [])[0];
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pg = (Array.isArray(pages) ? pages : (pages && pages.value) || [])[0];
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const sch = (Array.isArray(schs) ? schs : (schs && schs.value) || [])[0];
out.ids = { pcb: pcb.uuid, board: board && board.uuid, sch: sch.uuid, page: pg.uuid };

async function pads() {
  try { const r = await eda.pcb_PrimitivePad.getAll(); const a = Array.isArray(r) ? r : (r && r.ok ? r.value : []); return Array.isArray(a) ? a.length : -1; } catch (e) { return 'ERR'; }
}
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 20000);
out.before = await pads();

const variants = [
  ['no-uuid', {}],
  ['board-uuid', { uuid: board && board.uuid }],
  ['sch-uuid', { uuid: sch.uuid }]
];
for (const [name, opt] of variants) {
  let r;
  try { r = await eda.pcb_Document.importChanges({ ...opt, force: true }); } catch (e) { r = 'ERR ' + String(e && e.message || e).slice(0, 40); }
  let sv;
  try { sv = await eda.pcb_Document.save(); } catch (e) { sv = 'ERR'; }
  out.tries.push({ name, ret: r, saved: sv, pads: await pads() });
}
return out;
