const uuid = await eda.dmt_Project.createProject(
  'BREATH555v2',
  'BREATH555v2',
  undefined,
  undefined,
  '射随缓冲 + 压控恒流 8xLED 呼吸灯，锂电 + Type-C 充电'
);
await eda.dmt_Project.waitForReady(uuid, 60000);
return { uuid };
