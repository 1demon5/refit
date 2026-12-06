const uuid = await eda.dmt_Project.createProject('BREATH555v9', 'BREATH555v9', undefined, undefined, '三页分区 + 引线连接（版面最终版）');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
