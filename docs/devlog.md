# 开发日志

> 格式固定三行：做 / 卡 / 明天。这份文件是评审时"连续开发记录"的佐证。

## 2026-12-04（W1 · D1）
- 做：安装嘉立创EDA专业版 4.1.126 到 `D:\eda`；`doctor` 通过（connected:true，versionMatch:true）；`mode query` = HALF_OFFLINE；摸清 CLI 全部命令面，落成 `docs/cli-notes.md`
- 卡：官方检测脚本 `detect-easyeda-cli.ps1` 在本机报「参数类型不匹配」（ArgumentException），改用直接定位 exe + 手跑 `doctor`，已绕过
- 明天：跑官方 555 呼吸灯示例验证生成链路；建 GitHub 仓库并首次提交

## 环境基线（不要再变）
- 客户端：`D:\eda\lceda-pro\lceda-pro.exe`  4.1.126.e878aa07
- 工作区：`D:\refit`
- 模式：HALF_OFFLINE
- skill 参考：`D:\easyeda-cli-skill`（只读参考，不入库）

## 2026-12-04（W1 · D1 续）
- 做：用 CLI 从零生成 555 呼吸灯板原理图——建工程 / 建图页 / 解析 22 类真实料号 / 放置 24 个器件 / 打 18 个网络标签，全部落盘（`P1.esch2` 672KB），零人工点击
- 卡：CC2 的下拉电阻 R11 标签冲突未接上；R6 阻值偏大导致 LED 只有 1.7mA；DRC 与网表尚未校验
- 明天：打开原理图跑 DRC 清零 → 导网表逐网络核对 → 修 CC2 → 补 PCB
- 沉淀：`cases/555-board-test/design-notes.md`（电路结构 / 元件表 / 计算 / 网表 / 6 条已知问题）；tools 下 11 个可复用脚本

## 2026-12-04（W1 · D1 收尾）
- 做：v3 按官方架构（射随缓冲+压控恒流 8×LED）重建，37 器件 / 103 网络标签，原理图 DRC **0 错误**（10 警告，唯一浮空 U2.5 为有意悬空）；PCB 导入变更 + 保存成功，`PCB1.epcb2` 从 312B 增至 31KB
- 卡：`pcb_PrimitiveComponent.getAll()` 读不出器件数（返回空），无法用 API 确认 PCB 内器件是否齐；需换接口或图形化确认
- 明天：确认 PCB 器件数 → 自动布局 → 自动布线 → PCB DRC → 导出生产文件
- 认知升级：EDA API 的"假成功"出现三次——`createSchematic` 返 undefined 但成功、`addNetLabel` 返 ok 但未附着、`importChanges` 返 true 但必须 `save()` 才落盘。**"API 说成功"→"内存有"→"磁盘有"是三件事，必须三角验证。**
- 更正（23:10）：`importChanges` 不是"必须 save"，而是**根本没有导入**。传 PCB uuid 和传原理图 uuid 都返回 true，但 `pcb_PrimitiveComponent.getAll()` 三次均为 0，且 `PCB1.epcb2` 内查不到 `TLC555/TP4056/TYPE-C` 任一字符串、文件停在 31KB。**第 4 次假成功，且这次是真失败被误报为成功。**
- 下一步：需在 GUI 里手动点一次「设计 → 导入变更」判定是 CLI 模态限制还是 Board 关联缺失；若确为 CLI 不支持，则 Refit 的"降级为补丁+人工确认"预案正式启用。
