const uuid = await eda.dmt_Project.createProject('BREATH555v11', 'BREATH555v11', undefined, undefined, '单页 A4 + 整十格点 + 引线连接（交付版）');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
