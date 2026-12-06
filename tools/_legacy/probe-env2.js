const out = {};
async function t(name, fn) {
  try {
    const r = await fn();
    out[name] = { ok: true, value: r };
  } catch (e) {
    out[name] = { ok: false, err: String(e && e.message ? e.message : e) };
  }
}
await t('version', () => eda.sys_Environment.getEditorCurrentVersion());
await t('halfOffline', () => eda.sys_Environment.isHalfOfflineMode());
await t('edaPath', () => eda.sys_FileSystem.getEdaPath());
await t('libraries', () => eda.sys_FileSystem.getLibrariesPaths());
await t('projects', () => eda.sys_FileSystem.getProjectsPaths());
await t('currentProject', () => eda.dmt_Project.getCurrentProjectInfo());
return out;
