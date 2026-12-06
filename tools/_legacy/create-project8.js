const uuid = await eda.dmt_Project.createProject('BREATH555v8', 'BREATH555v8', undefined, undefined, '引线连接 + 三页分区（最终版）');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
