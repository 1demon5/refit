const uuid = await eda.dmt_Project.createProject('BREATH555v10', 'BREATH555v10', undefined, undefined, '单页 A4 + 引线连接（版面收口尝试）');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
