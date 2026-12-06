const uuid = await eda.dmt_Project.createProject(
  'Refit555Bench',
  'refit-555-breath',
  undefined,
  undefined,
  '锂电供电 555 呼吸灯 + Type-C 充电（Refit 环境验证用例）'
);
if (!uuid) throw new Error('createProject 返回 undefined，创建失败');
await eda.dmt_Project.waitForReady(uuid, 60000);
const info = await eda.dmt_Project.getProjectInfo(uuid);
return { uuid, info };
