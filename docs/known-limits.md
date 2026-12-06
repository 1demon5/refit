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
| **读** PCB 器件/焊盘/网络/走线/过孔 | `src/ingest/epcb.py`（离线解析 `.epcb2`） | ✅ | **2026-12-06 更正**：`.epcb2` 与 `.esch2` 同为逐行 JSON，source 层可直接读，不需要客户端 |
| 制造文件 | `pcb_ManufactureData.getManufactureData` | ❌ | 官方文档：**仅私有化部署版本有效**，其他版本 throw |

## 二、五个"假成功"陷阱

| # | 现象 | 真相 | 防御 |
|---|---|---|---|
| 1 | `createSchematic` 返回 `undefined` | 实际创建成功 | 用 `getAllSchematicsInfo()` 回读 |
| 2 | `addNetLabel` 返回 `ok:true` | 标签未附着到引脚 | `sch_Drc.check` 交叉验证 |
| 3 | `importChanges` 返回 `true` | 零变更（半自动接口） | 数焊盘 + 看文件体积 |
| 4 | 界面显示器件 | 只在内存，未落盘 | 查磁盘文件大小与时间戳 |
| 5 | `pcb_Document.save` 返回 `true` | 文件未变化（无内容可写） | 对比 mtime |

| 6 | `sch_ManufactureData.getBomFile({fileName,fileType})` | 不报错，返回 9 字节、内容 `"undefined"`、名为 `[object Object].xlsx` 的**假文件** | 该接口是**位置参数**：`getBomFile('bom','csv')`；且必须校验 `size` 与文本内容 |

| 7 | `sch_SourcePrimitiveComponent.add` 后**立刻** `sch_SourcePin.getGeometry` | 坐标可能未稳定，据此画的线落到错位置；`connectPin` 仍返回 `ok`，但落盘后引脚悬空 | 先 `waitForPersistReady`，**重读一次引脚几何**再连线；必要时重画 |

**结论**：`API 说成功` → `内存有` → `磁盘有` 是三件独立的事，必须三角验证（返回值 / 回读 / 文件体积与时间戳）。
**共同根因都是「异步结构没就绪就取了数据」**——写操作后一律「等就绪 → 重读 → 校验」。

> **后续更正（2026-12-06）**：这 11 个「假成功」里有 8 个不是 EDA 的问题，而是**取数路径**的问题
> ——我们隔着客户端会话取数据。`.eprj3` 是纯文本文件夹工程，直接解析源文件即可，
> 八个工程实测与网表逐引脚零差异。见 `docs/offline-ingest.md`。
> 本节保留原样，作为「CLI 路线边界」的实测记录。

> 另有第 10 个坑，性质不同：**调用方给了错的输入，接口忠实执行**。
> 替换器件时给两个电容传了同一组坐标 `(400,340)`，第二个器件被放到第一个的位置，
> 引脚落进别人的导线，网表被污染。修复：未显式传坐标时自动读器件当前位置。
> 规矩：**能自动读的，就不要让调用方传。**

## 三、截图与取景（4.1.126 实测，均为不稳定接口）

| # | 现象 | 真相 |
|---|---|---|
| 1 | headless 会话里改完内容再 `getCurrentRenderedAreaImage` | 可能拿到**上一帧缓存**，画面不更新 |
| 2 | 可见窗口（`--headless false`）里取图 | 返回 `null`；分屏树里只有 `Start Page`，`openDocument` 不开标签页 |
| 3 | 两次 `zoomToRegion` 传同一矩形 | 取到不同缩放，两张图无法逐像素对齐 |
| 4 | `zoomTo(x, y, scaleRatio, tabId)` | 报 `Cannot destructure property 'x'`（参数形状文档未给全） |

**结论**：截图只能作为**示意**，不能作为像素级判据。要做前后对比，正确姿势是：

```
两次各开一个会话取图（每个会话的"首帧"是可靠的）
  → 裁剪到同一器件区域
  → 判定依据仍用网表比对，而不是像素差
```

> ### 更正（2026-12-06）：改用离线查看器渲染后，这条限制不再成立
>
> 上面四条不稳定，全部出在**"让 800MB 客户端去画一张图"**这件事上。换成
> `easyeda-viewer` 做离屏渲染（`tools/view_export.py`）之后：
>
> - 同一个渲染引擎、同一尺寸、同一输入 → **幂等**，两次导出逐像素可比
> - 不需要会话、不碰 canvas 层，也就没有缓存帧、缩放漂移这些问题
> - 8 个文件的工程，加载 + 出图 **1.5 秒**
>
> Case A 实测：两次导出的差异 0.35%，且全部落在 U3 那一个区域，
> 其余区域**逐像素为零**。像素差现在**可以**当判据用（`src/verify/pixel.py`）。
>
> 保留原文是因为"CLI 路线的边界"本身是有价值的实测记录——
> 但结论要更新：**能离线渲染的就别开客户端去截图。**

## 四、其他硬约束

- **A4 图框有内缩边框**：器件坐标须落内框内，否则 `OBJECTOUTSIDESHEET` 一次性报 73 条。实测安全区约 `x∈[260,860] y∈[120,600]`。
- **裸编辑器会话无"当前工程"**：`open` 不带 `--path` 时所有写接口失败。
- **工程树是异步的**：`open` 完立刻 `getAllSchematicsInfo()` 可能返回空数组，必须轮询（`context()` / `exportNetlist()` 均已内置 30 次重试）。
- **运行时命名空间是小写**：`eda.sch_Drc`、`eda.pcb_Document`；文档里的 `SCH_Drc` / `PCB_Document` 取不到。
- **两套参数约定并存**：`lib_*`（如 `lib_Symbol.getGeometry`）用**位置参数**，`sch_*` 用**对象参数**，混用会报"缺少必传参数"。
- **多会话同工程会互相干扰**：会出现 `SESSION_DEAD` 或读到空工程树；`session close` 返回 `ok` 但会话仍留在列表里（仅标记关闭）。
- **PowerShell 抓不到 stdout**：用管道或 Python `subprocess`。

## 五、对 Refit 的设计含义

1. **Agent 专注原理图级**：读工程、提约束、算匹配、出变更、跑 DRC、渲染图纸——这条链 100% 可自动化。
2. **"落地到 PCB"必须人机协同**：导入变更、保存、布局布线、出制造文件，交给人。
3. **所有写操作后必须三角验证**，禁止凭返回值判定成功——这本身就是体检模块的方法论。
4. **不要假设 PCB 侧接口可用**：即使存在同名方法，也可能返回 null 或静默失败。

> 这不是妥协，是把有限的十周投在能自动化的那 70%。
