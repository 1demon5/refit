const projects = await eda.sys_FileSystem.getProjectsPaths();
const libraries = await eda.sys_FileSystem.getLibrariesPaths();
const edaPath = await eda.sys_FileSystem.getEdaPath();
const version = await eda.sys_Environment.getEditorCurrentVersion();
const halfOffline = await eda.sys_Environment.isHalfOfflineMode();
return { projects, libraries, edaPath, version, halfOffline };
