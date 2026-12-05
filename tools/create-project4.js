const uuid = await eda.dmt_Project.createProject('BREATH555v4', 'BREATH555v4', undefined, undefined, 'Refit 回归用例：修正网表 + 坐标唯一性硬约束');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
