const uuid = await eda.dmt_Project.createProject('BREATH555caseA', 'BREATH555caseA', undefined, undefined, 'Case A：同封装换芯（TP4056 -> KTP 变体）');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
