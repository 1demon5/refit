const out = {};
async function t(n, f) { try { out[n] = { ok: true, v: await f() }; } catch (e) { out[n] = { ok: false, e: String(e && e.message || e) }; } }
await t('current', () => eda.dmt_Project.getCurrentProjectInfo());
await t('schematics', () => eda.dmt_Schematic.getAllSchematicsInfo());
await t('pages', () => eda.dmt_Schematic.getAllSchematicPagesInfo());
await t('boards', () => eda.dmt_Board.getAllBoardsInfo());
await t('projects', () => eda.dmt_Project.getAllProjectsInfo());
return out;
