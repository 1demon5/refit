# 能力边界（实测）

> 本文记录嘉立创EDA CLI 在 **v4.1.126 / Windows / 半离线模式** 下的真实可用性。
> 每一条都是实测结论，不是文档推测。**新增结论请附验证日期。**

## 一、可用性矩阵

| 环节 | 接口 | 可用性 | 实测结论 |
|---|---|---|---|
| 桥接探测 | `lceda-pro doctor` | ✅ | `ok/connected/versionMatch` 全 true |
| 运行模式 | `mode query` | ✅ | `HALF_OFFLINE` |
| 建工程 | `dmt_Project.createProject` | ✅ | 但返回 `undefined` 也可能是成功，必须回读 |
| 建原理图/图页 | `dmt_Schematic.createSchematic` | ✅ | 同上，**成功也返回 undefined** |
| 器件检索 | `lib_Device.search` | ✅ | 按型号/名称匹配，**不按参数**；搜 `10K` 返回的是 BGA 芯片 |
| 属性检索 | `lib_Device.searchByProperties` | ✅ | 配合封装前缀过滤可稳定取到 0603/0805 真实料号 |
| 按 C 号取料 | `lib_Device.getByLcscIds` | ✅ | 最精确，推荐用于阻容 |
| 放置器件 | `sch_SourcePrimitiveComponent.add` | ✅ | 需 `libraryUuid + name + x/y` |
| 读引脚几何 | `sch_SourcePin.getGeometry` | ✅ | 返回连接点绝对坐标、side、bodyBBox |
| 网络标签 | `sch_SourcePrimitiveAttribute.addNetLabel` | ⚠️ | **返回 ok ≠ 附着成功**，密集引脚区偶发不附着，必须 DRC 交叉验证 |
| 引线 | `sch_SourcePrimitiveWire.add` | ✅ | 支持直接带 `net`；比标签更稳，**推荐用于补接** |
| 原理图 DRC | `sch_Drc.check` | ✅ | 需先把原理图设为活动文档，否则报 `doctype(0) not support` |
| 原理图渲染 | `dmt_EditorControl.getCurrentRenderedAreaImage` | ✅ | 返回 Blob，需 FileReader 转 base64 |
| 原理图 → PCB 导入 | `pcb_Document.importChanges` | ⚠️ | **返回 true 但零变更**；该接口是半自动的，必须人工点「应用修改」 |
| 保存 | `pcb_Document.save` | ⚠️ | 界面改动默认不落盘，需人工 Ctrl+S |
| PCB 图元读取 | `pcb_PrimitiveComponent/Pad/Line.getAll` | ❌ | `Cannot read properties of null (reading 'map')`（v4.1.126 SDK 内部错误） |
| 自动布局 | `pcb_Document.autoLayout` | ❌ | 调用阻塞到超时 |
| 自动布线 | `pcb_Document.autoRouting` | ❌ | 需渲染上下文；且无板框时报「请先绘制板框！」 |
| 3D 渲染导出 | `pcb_RayTracerEngine.exportImage` | ❌ | 返回 null，需 GUI 真实渲染 |
| 制造文件 | `pcb_ManufactureData.getManufactureData` | ❌ | 官方文档：**仅私有化部署版本有效**，其他版本 throw |

## 二、五个"假成功"陷阱

| # | 现象 | 真相 | 防御 |
|---|---|---|---|
| 1 | `createSchematic` 返回 `undefined` | 实际创建成功 | 用 `getAllSchematicsInfo()` 回读 |
| 2 | `addNetLabel` 返回 `ok:true` | 标签未附着到引脚 | `sch_Drc.check` 交叉验证 |
| 3 | `importChanges` 返回 `true` | 零变更（半自动接口） | 数焊盘 + 看文件体积 |
| 4 | 界面显示器件 | 只在内存，未落盘 | 查磁盘文件大小与时间戳 |
| 5 | `pcb_Document.save` 返回 `true` | 文件未变化（无内容可写） | 对比 mtime |

**结论**：`API 说成功` → `内存有` → `磁盘有` 是三件独立的事，必须三角验证（返回值 / 回读 / 文件体积与时间戳）。

## 三、其他硬约束

- **A4 图框有内缩边框**：器件坐标须落内框内，否则 `OBJECTOUTSIDESHEET` 一次性报 73 条。实测安全区约 `x∈[260,860] y∈[120,600]`。
- **裸编辑器会话无"当前工程"**：`open` 不带 `--path` 时所有写接口失败。
- **运行时命名空间是小写**：`eda.sch_Drc`、`eda.pcb_Document`；文档里的 `SCH_Drc` / `PCB_Document` 取不到。
- **多会话同工程会互相干扰**：会出现 `SESSION_DEAD` 或读到空工程树。
- **PowerShell 抓不到 stdout**：用管道或 Python `subprocess`。

## 四、对 Refit 的设计含义

1. **Agent 专注原理图级**：读工程、提约束、算匹配、出变更、跑 DRC、渲染图纸——这条链 100% 可自动化。
2. **"落地到 PCB"必须人机协同**：导入变更、保存、布局布线、出制造文件，交给人。
3. **所有写操作后必须三角验证**，禁止凭返回值判定成功——这本身就是体检模块的方法论。
4. **不要假设 PCB 侧接口可用**：即使存在同名方法，也可能返回 null 或静默失败。

> 这不是妥协，是把有限的十周投在能自动化的那 70%。
