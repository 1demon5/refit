const uuid = await eda.dmt_Project.createProject('BREATH555v3', 'BREATH555v3', undefined, undefined, '射随缓冲+压控恒流 8xLED');
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
