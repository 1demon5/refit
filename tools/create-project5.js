const uuid = await eda.dmt_Project.createProject('BREATH555v5', 'BREATH555v5', undefined, undefined, 'Refit 回归用例：修正网表 + A3 图页 + 间距硬约束');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
