const uuid = await eda.dmt_Project.createProject('REFITCaseA0', 'REFITCaseA0', undefined, undefined, 'Refit Case A 对照工程：未换芯基线');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
