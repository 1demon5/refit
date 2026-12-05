const uuid = await eda.dmt_Project.createProject('BREATH555v6', 'BREATH555v6', undefined, undefined, '三页分区版：充电 / 555+驱动 / LED 阵列');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
