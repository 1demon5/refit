# CLI 实测笔记（W1 第 1 天完成）

> 环境实测时间：2026-12-04 22:28  
> 实测对象：本机已安装的客户端，非文档推测。**以本文件为准，文档过期了回来改这里。**

## 环境事实

| 项        | 实测值                                                                 |
| -------- | ------------------------------------------------------------------- |
| 发行版      | `lceda-pro`（嘉立创EDA 专业版，国内版）                                         |
| 版本       | `4.1.126.e878aa07`                                                  |
| 可执行文件    | `D:\eda\lceda-pro\lceda-pro.exe`（**不在 PATH，必须写全路径**）                |
| 安装目录     | `D:\eda\lceda-pro`                                                  |
| 运行模式     | `HALF_OFFLINE`（半离线：工程存本地，器件库可联网查）                                   |
| doctor   | `ok:true` `connected:true` `versionMatch:true` `resultChannel:true` |
| endpoint | `JLCEDAProd96dc040`                                                 |
| 当前会话     | 1 个，`origin=user`，`path=null`（只开了裸编辑器，没开工程）                         |

**版本门槛**：CLI 需 ≥4.1.70，Source API 需 ≥4.1.83。4.1.126 全部满足。

---

## 命令面（`--help` 实测，4.1.126）

| 命令                              | 作用                                              | 对 Refit 的用处         |
| ------------------------------- | ----------------------------------------------- | ------------------- |
| `doctor`                        | 探测端点身份与桥接状态                                     | 每次会话开场必跑            |
| `open --path <工程> [--headless]` | 打开工程，返回 session id；**`.eprj3` 文件夹工程与编辑器双向同步**   | 核心：改盘上文件即自动重载       |
| `open`（不带 path）                 | 开裸编辑器                                           | 建新工程前先要有会话          |
| `activate` / `stop`             | 唤起窗口 / 优雅停止                                     | 调试用                 |
| `session list/close/abort`      | 会话管理                                            | 每轮跑完清理，避免锁文件        |
| `mode query/switch`             | 查询/切换 离线 ↔ 半离线                                  | 器件库查询需要半离线；断网时判因    |
| `invoke`                        | 按 `扩展id.类.方法` 调编辑器函数                            | **所有读写都走这里**        |
| `functions`                     | 列出会话已知扩展                                        | 摸接口                 |
| `doc api`                       | 查 `eda` 命名空间（surface/class/method，或 `--search`） | **接口唯一权威来源**        |
| `doc format`                    | 查 `.esch2/.epcb2/.epan2` 格式定义                   | 直接写源文件时用            |
| `format validate`               | 校验 eprj3 源文本（结构/JSON/交叉引用）                      | **写完先验再打开，省一次翻车**   |
| `--mcp stdio\|http`             | 起 MCP 服务                                        | 后续可给 Agent 挂 MCP 通道 |

---

## 五个坑（都是实测撞到的）

### 1. PowerShell 抓不到 stdout

官方 `--help` 末尾原话：PowerShell 无法捕获这个程序的 stdout。

```powershell
$x = & lceda-pro --help        # 空
& lceda-pro --help > out.txt   # 空文件
```

必须用管道或重定向：

```powershell
& $e --help | Out-String
Start-Process -FilePath $e -ArgumentList "doctor" -Wait -RedirectStandardOutput out.json
```

> 对我们的影响：**Python 的 `subprocess.run(capture_output=True)` 不受影响**，所以摄取层用 Python 写就行，别用 PowerShell 包壳。

### 2. 控制台中文乱码

`doc api` 返回的中文是 UTF-8，但 PowerShell 默认按 GBK 解码，会看到 `å˜‰ç«‹åˆ›`。跑之前先设：

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8
```

### 3. `NODE_OPTIONS` 告警（无害）

每次调用 stderr 会吐一行 `Most NODE_OPTIONs are not supported in packaged apps`。这是本机环境变量带进去的，**不影响 JSON 结果**。写脚本时把 stderr 当噪音丢掉。

### 4. `createProject` **不初始化任何文档**

官方说明：新建工程后 `getAllBoardsInfo` 返回空数组，必须**显式**创建 schematic / pcb / board / 首页。

签名（`eda.dmt_Project.createProject`，visibility=**beta**）：

```
createProject(projectFriendlyName, projectName?, teamUuid?, folderUuid?,
              description?, collaborationMode?, fileFormat?)
→ 返回工程 UUID，undefined 表示失败
```

- `fileFormat` 默认 `EPRJ3`，**仅在半离线/全离线模式生效**（我们正好是 HALF_OFFLINE）
- 工程树是**异步**更新的，建完立刻读会拿到旧数据 → 先调 `waitForReady` 再回读

### 5. 原理图 Source API 稳，**PCB source 还是 alpha**

官方原文：`read/write schematic data through the fast, async Source APIs (PCB source is alpha)`。  
`PCB_SourcePrimitiveComponent` 等类标 alpha，`doc api` 里可能查不到方法。

> **对 Refit 的直接后果**：原理图改造走 Source API（快、不需要打开页面），PCB 变更只能走 canvas API 兜底（慢、需要激活页面）。这印证了方案里"CLI 缺写接口就降级为补丁+人工确认"的预案——**W7 的能力盘点，现在已经有答案了**。

---

## 实测确认的 API 命名（写代码时直接用）

| 用途       | 接口                                                                    |
| -------- | --------------------------------------------------------------------- |
| 建工程      | `eda.dmt_Project.createProject(...)`                                  |
| 等工程树同步   | `eda.dmt_Project.waitForReady` / `getProjectInfo(uuid)`               |
| 读工程列表    | `eda.sys_FileSystem.getProjectsPaths()`                               |
| 读库路径     | `eda.sys_FileSystem.getLibrariesPaths()`                              |
| 编辑器运行时版本 | `eda.sys_Environment.getEditorCurrentVersion()`                       |
| 是否半离线    | `eda.sys_Environment.isHalfOfflineMode()`                             |
| 原理图图元写入  | `eda.sch_SourcePrimitive*`，如 `eda.sch_SourcePrimitiveWire.add({...})` |
| 写后落盘屏障   | `eda.sch_SourceDocument.waitForPersistReady({ projectId })`           |
| 全文档一致性屏障 | `eda.sch_Document.waitForAllDocsConsistent({ timeoutMs })`            |

**两个屏障的用法**（官方强调，最容易漏）：

```
await 写操作()
await waitForPersistReady({ projectId })     // 等落盘
await waitForAllDocsConsistent({ timeoutMs }) // 等所有文档一致，才能读派生结果
```

漏了屏障就"命令成功但读到旧数据"——这正是那种"看着没报错、其实没写进去"的假成功。

---

## 下次要补的

- [ ] `doc api --surface` 拉全 `eda` 命名空间类清单，落成 `docs/api-surface.md`
- [ ] `functions` 列一次，看有哪些扩展
- [x] 建一个最小工程，验证 createProject → createSchematic → 放置器件 → 回读 的完整写路径
- [ ] 属性精确搜索（`searchByProperties`）：模糊搜索查不到通用阻容，必须走属性过滤
- [ ] `functions` 列一次，看有哪些扩展
- [ ] 三个开源素材工程的导出实测（网表/BOM/器件属性 各是什么格式）

---

## 实测：最小写路径闭环（2026-12-04 22:40）

已验证跑通，四步全部落地到磁盘：

```javascript
// 1. 建工程（fileFormat 默认 EPRJ3，仅半离线/全离线生效）
const uuid = await eda.dmt_Project.createProject('Refit555Bench', 'refit-555-breath',
              undefined, undefined, '描述');
await eda.dmt_Project.waitForReady(uuid, 60000);

// 2. 建原理图与图页
const sUuid = await eda.dmt_Schematic.createSchematic('Board1');
const pUuid = await eda.dmt_Schematic.createSchematicPage(sUuid);

// 3. 放置器件（libraryUuid 取自 lib_Device.search 的返回项）
const res = await eda.sch_SourcePrimitiveComponent.add({
  projectId, schematicName: 'Schematic1', pageName: 'P1',
  libraryUuid: '0819f05c4eef4c71ace90d822a990e87',
  name: 'NE555', x: 200, y: 150, designator: 'U1'
});
await eda.sch_SourceDocument.waitForPersistReady({ projectId });
```

磁盘产物（实证）：

```
projects/Refit555Bench/
├── Refit555Bench.eprj3
├── sch/Schematic1/P1.esch2      ← 含 NE555 器件记录
├── pcb/PCB1.epcb2                ← open 时自动生成
└── panel/Panel1.epan2
```

### 三个新坑（比接口本身更值钱）

**① `createSchematic` 成功也返回 `undefined`。**
按返回值判断会误判失败，实际工程树里 `Schematic1` + 页 `P1` 已经建好了。**必须 `getAllSchematicsInfo()` 回读**才算数。这就是典型的"返回值撒谎"，也是我们做 Refit 时必须防的同一类问题。

**② 裸编辑器会话没有"当前工程"。**
`open` 不带 `--path` 开的会话，`dmt_Project.getCurrentProjectInfo()` 返回空，所有写接口全部失败。**必须先 `open --path <...eprj3>`**，让工程进入会话。

**③ 通用阻容不能用模糊搜索。**
`lib_Device.search('10K')` 返回的是 BGA 芯片、排阻、电位器——全是噪音。搜索按"型号/名称"匹配，**不是按参数**。查通用阻容要用 `searchByProperties`（带封装 + 阻值条件），或用 `getByLcscIds` 直接按立创编号取。

### 器件库实测可查到的（IC 类按型号查很准）

| 需求 | 型号 | 立创编号 | 封装 |
|---|---|---|---|
| 555（3.7V 可用） | TLC555IDG4 | C1520370 | SOIC-8 |
| 锂电充电 | TP4056 | C9900002169 | ESOP-8 |
| Type-C 母座 | TYPE-C | C9900012652 | SMD |
| 二极管 | 1N4148 | C9900009645 | SOD-123 |
| 定时 IC（3.7V **不可用**） | NE555 | C504549 | SOP-8 |

> **工程判断**：NE555 最低工作电压 4.5V，单节锂电 3.0–4.2V 带不动，必须换 **TLC555**（CMOS，2–15V）。所以先前放的 `U1 NE555` 是错的，后面要替换。
