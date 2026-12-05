const uuid = await eda.dmt_Project.createProject('REFITCaseA', 'REFITCaseA', undefined, undefined, 'Refit Case A 演示工程：换芯前后同工程取图');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
