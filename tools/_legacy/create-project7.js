const uuid = await eda.dmt_Project.createProject('BREATH555v7', 'BREATH555v7', undefined, undefined, '引线连接版：7 页分区 + 短引线带网名');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
