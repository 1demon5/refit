const uuid = await eda.dmt_Project.createProject('BREATH555caseA2', 'BREATH555caseA2', undefined, undefined, 'Case A v2：碰撞感知换芯');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
