const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const p = Array.isArray(pages) ? pages[0] : (pages && pages.value && pages.value[0]);
const keys = Object.keys(p || {});
const tb = p && p.titleBlockData;
return { keys, name: p && p.name, width: p && p.width, height: p && p.height,
         size: tb && tb['Page Size'], titleBlockKeys: tb ? Object.keys(tb) : null };
