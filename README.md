# Refit · 换芯不换板

> **约束保全式工程改版 Agent** —— 一句话说清怎么改（"把 U3 换成 TP4056"），它把工程师拿到这句话后本该自己做的判断全做一遍：读工程 → 认位号 → 认型号 → 封装闸 → 引脚踏勘 → 重映射计划 → 沙盘推演 → 约束账本 → 电气体检 → 隐患差分 → 判定，**自证"除预期改动外零差异"**。
>
> 判定只有 `GO / HOLD / REFUSE / NEED_INFO` 四种结论 + `ERROR`，**不改你工程一个字节**——落地按它给的清单人工执行，因为 EDA CLI 的写接口实测不可靠（见下方「能力边界」）。

`#嘉立创EDA CLI API AI硬件开发工具生态热身赛`

**参赛赛道**：AI Agent 赛道　|　**展示页**：[1demon5.github.io/refit](https://1demon5.github.io/refit/)　|　**立项时间**：2026-12-03　|　**一句话**：别人做"能不能画出来"，我们做"改完怎么证明没改坏"。

---

## 为什么做这个

硬件改版（主控缺货换型、接口换代、降本换料）是每个硬件团队的高频动作，但工具链几乎空白。

- EDA 的"更新 PCB"只做三端同步，**不回答"该改什么"**
- 改完**没人能证明"除了预期改动别处没动"**
- 更隐蔽的是改版引入的新隐患（换了 LDO 去耦没跟着改、上拉接到另一个电压域），**语法级 ERC 查不出**，打样回来才炸

现有工具要么做"从零生成"，要么只做"改完之后跑一遍 DRC"。真实改版的难点是**约束保全**，不是生成；DRC 绿也不等于板子对。

> 与官方《用 AI 调 CLI 设计 PCB》教程的定位差异，见 [`docs/vs-official-ai-tutorial.md`](docs/vs-official-ai-tutorial.md)：**他们做 0→1，我们做 1→1.1**，互补不竞争。

---

## 两个别人没有的点

| | 能力 | 现状 |
|---|---|---|
| **1** | **约束账本** —— 五类不可动约束（差分对 / 调试口 / 晶振 / 电源域 / 锁定网络）落盘，改版后逐条校验违反数 | `docs/constraints.md` |
| **2** | **零差异自证** —— 每次改版产出 ECO 变更单：拓扑 / 物料 / 语法 / 语义四类证据合一，未采集项显式标注而不是空表充通过 | `cases/*/ECO.md` |

配套能力：

| # | 能力 | 说明 |
|---|---|---|
| 3 | 电气裕量体检 | 4 条可判规则 + 1 条启发式；12 个注入缺陷 12/12 检出、正常板 0 误报 |
| 4 | 候选料匹配与引脚重映射 | 封装兼容 + 引脚功能签名 + 电气降额；硬冲突**拒绝执行而非硬改** |
| 5 | 铜连通 / 板框 / 三端判据 | 真实 PCB 布线后全项复验，判据不为让数字变绿而放宽阈值 |

正确性由程序对拍与 DRC 实跑裁决，模型只出候选。

---

## 仓库结构

```
refit/
├── README.md              本文件
├── ACCEPTANCE.md          验收表（A1–A13，每项的限定条件写在行内）
├── dashboard.html         验收看板（数字由 src/report/dashboard.py 现场生成）
├── src/
│   ├── agent/             一句话改版编排层：意图解析 → 重映射 → 沙盘 → 判定
│   ├── ingest/            .eprj3 / .esch2 / .epcb2 离线直读
│   ├── decide/            候选料匹配 · 引脚重映射 · 外围重算
│   ├── verify/            铜连通 · 板框开孔 · 引脚末端重合 · 硬冲突拒绝
│   ├── constraints/       约束账本（五类不可动项）
│   ├── health/            电气裕量体检 + 改版前后隐患差分
│   ├── eda/               CLI 桥接（写操作一律留给人工）
│   ├── web/               本地只读界面（http.server，零依赖）
│   ├── bench/             多层板基准（层数 / 过孔 / 铜皮 / 连通性）
│   └── demo.py            48 判项离线自检（离线读 evidence/，验判据本身）
├── tests/                 单测（标准库 unittest，不依赖 EDA 客户端）
├── fixtures/              可跑通的 .eprj3 工程（REFITCaseE 含真实 PCB）
├── samples/               多层样本（四层官方的 + 六层合成的，gitignore，脚本可取）
├── evidence/              原始存证：网表 / DRC / 图 / 像素差分（demo 读的就是这些）
├── cases/                 五案例 ECO 变更单 + 555 链路验证用例
├── compat/                多模型兼容性矩阵与真实运行记录
├── runs/                  agent 每次运行的 RUN.md / RUN.json
├── docs/                  cli-notes · known-limits · devlog · 各案例说明
└── tools/                 在用的脚本（历史调试脚本归档在 _legacy/）
```

---

## 测试案例

| 案例 | 改版形态 | 结论 | 证据 |
|---|---|---|---|
| **A** 同封装换芯 | `TP4056` → `TP4056(KTP)`，封装不变 | ✅ PASS（5 项判据） | `cases/case-a/ECO.md` |
| **B** 同封装换主控 | `CH32V203C8T6` → `GD32F303CCT6`，48/48 脚同名映射 | ✅ PASS（5 项） | `cases/case-b/ECO.md` |
| **C** 异引脚换主控 | `CH32V203C8T6` → `GD32E230C8T6`，目标 35/36 脚是 GPIO → V33 5→4、GND 4→3 | ✅ PASS（5 项） | `cases/case-c/ECO.md` |
| **D** 外围重算 | 晶体 CL `12pF → 8pF`，负载电容 `15pF → 5.6pF`，真换料落地 | ✅ PASS（3 项，BOM/DRC 未采集已标注） | `cases/case-d/ECO.md` |
| **E** 接口换代 | `Micro-USB` → `Type-C-16P`，新增 2 颗 5.1k CC 下拉、2 个网络 | ✅ PASS（5 项）· 原理图侧 | `cases/case-e/ECO.md` |
| **F** 总线语义 | CH32V203 + AT24C02 + 4.7k 上拉，换芯后 I²C 挂载关系与上拉归属全等价 | ✅ PASS（含 3 个负例） | `docs/case-f.md` |

> 案例目录含 `ECO.md`（五类证据合一）；A/B/C 另有 `VERIFY.md`（怎么做、怎么判），D/E 的判据说明在 ECO 内，F 见 `docs/case-f.md`。
> 证据原始文件在 `evidence/case-*/`，已入库，可直接打开核对。

---

## 当前进度

验收表见 [`ACCEPTANCE.md`](ACCEPTANCE.md)：**13 项全过（A1~A13）**，每项的**限定条件都写在行内**（如 A5「差分对类未被真实数据触发、PCB 级约束未实现」、A9「跑通指三家都成功调用，不是都答对」、A12「未在全新操作系统验证」）。demo 判项口径：**48 判项 = 46 已判全绿 + 2 项现场项**（EDA 客户端 / 工程目录）离线不判。
每日进展见日报：[`12-05`](docs/DAILY-2026-12-05.md) · [`12-06`](docs/DAILY-2026-12-06.md) · [`12-07`](docs/DAILY-2026-12-07.md)。

---

## 验收看板（一页看完）

[`dashboard.html`](dashboard.html) 把 **46+2 个判项（46 已判 + 2 项现场项）、五个案例的五维证据、证据图、能力边界** 汇到一页，浏览器直接打开即可。

首页第一屏是**结论卡**：每个案例一行，直接回答「现在能打样吗」——✔ 可以打样 / ◐ 原理图可改（PCB 侧未涉及）/ ✘ 暂不可改，并指出卡在哪一条。**不用自己翻译全部判项。**

**它不是手写的。** 每个数字都是现场算出来的：

```bash
python -m src.report.dashboard      # 重新生成 dashboard.html
```

判项来自 `src/demo.py`（与 `python -m src.demo` 同一套代码），案例数字来自 `src/report/eco.py`（与 `ECO.md` 同一套代码）。
两处口径天然一致，不存在「文档写 PASS、实际跑 FAIL」的可能 —— **改版后重跑一条命令，看板自动跟着变**。

---

## 一句话改版（入口）

说一句「把 U3 换成 TP4056」，它把工程师拿到这句话之后本该自己做的判断全做一遍：
读工程 → 认位号 → 认型号 → 封装闸 → 引脚踏勘 → 重映射计划 → 沙盘推演 →
约束账本 → 体检对比 → 越界检查 → 判定。

```bash
python -m src.agent "把 U3 换成 TP4056，成本降下来" --project <工程目录>
```

判定只有五种，含义写死：

| 判定 | 含义 |
|---|---|
| `GO` | 计划成立，按清单落地 |
| `HOLD` | 计划成立，但引入新隐患 / 出现悬空网 / 目标引脚表未核验，要人看一眼 |
| `REFUSE` | 硬冲突（封装不同、脚数不同、信号缺失），**不产出半成品计划** |
| `NEED_INFO` | 缺信息（型号、位号、意图），把缺什么原样告诉你，不猜 |
| `ERROR` | 工程读不进来 |

**它不改你的工程，一个字节都不写。** 沙盘在内存里推演，落地由人执行 —— 因为
`importChanges` 会返回 true 却零变更、保存要人工 Ctrl+S、PCB 图元读不了。
这五步人工动作每次都会单独列出来，不混在自动结果里。

目标型号不在库里时，三种补数据的办法（不会编一份引脚表）：

```bash
--lcsc C3001172        # 客户端开着时现场取引脚表并缓存
--pins-file pins.csv   # 你自己的引脚表，「脚号,脚名」两列
--assume-same-pinout   # 你确认与源器件脚位一一对应；不核验，结论降为 HOLD
```

只体检（不改任何东西）：

```bash
python -m src.agent "检查一下这块板" --project <工程目录>
```

单测（标准库 unittest，不依赖 EDA 客户端与本机工程目录）：

```bash
python -m unittest discover -s tests -v
```

界面（本地起、只绑 127.0.0.1、同样只读，不用装 flask）：

```bash
python -m src.web          # 浏览器打开 http://127.0.0.1:8899
```

选工程 → 说一句话 → 看 13 阶段推演、重映射计划、判定和「需要你动手 5 步」。

结果页会给三张图，不只给表：

| 图 | 画的是什么 | 口径 |
|---|---|---|
| **换版前后对比** | 同一份逐脚数据画两栏：改前 / 改后，脚号逐行对齐 | 有变化的脚标红；改后不再接网络的写「（悬空）」，留白不算 |
| **板子 · 布局** | 板框 + 每颗器件的外接框 + 位号，被换那颗套橙色虚线框 | 坐标来自 `.epcb2`，比例即实际尺寸 |
| **板子 · 走线** | 走线按铜层上色，过孔与焊盘照实画 | 不是 3D 渲染，不含丝印、铜皮填充与阻焊 |

```bash
python -m src.web.boardview <工程目录> --des U1 --out board.svg   # 命令行也能单独出图
```

工程没有 PCB（只画了原理图）时，界面直接说「画不出板级视图」，**不用示意图冒充**。

左栏会把**这个工程里的每一颗器件摊开**：位号、型号、封装、脚数、网络数，按类别分组，可搜索。
点一行就把「把 U1 换成 」填进输入框；主控那一行点开还会列出**型号库里同封装的替代型号**，
点一下直接成句。这样不用凭记忆敲位号 —— 敲错一个字符，推演只会回「工程里没有」，白跑一趟。

清单只读工程文件，不猜：电阻电容这类库里没有引脚表的器件，如实显示「无可选替代」，不编。
命令行里也能单独看：

```bash
python -m src.agent.catalog <工程目录>
```

---

## 型号库（内置 + 你机器上的工程）

换芯要算得出来，前提是有目标型号的引脚表。内置库只有几十颗，覆盖不了真实工程。

所以还支持**扫本机已有的 LCEDA 工程**——同一颗料在别的板上用过，那份引脚表就在文件里：

```bash
python -m src.agent.libscan <目录> [<目录>...]     # 只读 .esch2，不联网、不动你的工程
python -m src.agent.libscan --list                 # 看索引里现在有哪些型号
```

界面上对应左侧「型号库」：显示内置几个 / 本机扫到几个，填个目录点「扫描」即可。
实测本机 28 个工程 → 22 个型号，其中 `GD32F303CCT6` 这类内置库没有的料，
扫完就能直接作为换型目标。

**只抄不猜**：脚数 < 4、脚号重复、脚名空或就是脚号、同型号在两块板上引脚名不一致的，
一律不收（最后一种整条剔除）。宁可库里没有，也不拿互相矛盾的引脚表去算计划。

导出公开静态站时用 `REFIT_LIB_LOCAL=0` 关掉本机索引，别人机器上的料不进入公网页面。

### 脚位兼容 ≠ 固件能跑

换芯时还会单独给一条内核提醒（`src/decide/core.py`，按型号系列前缀识别）：

```
CH32V203C8T6 → GD32F303CCT6  内核不同：RISC-V → Cortex-M4，固件必须重写
```

它不修改判定结果——判定说的是「硬件计划是否成立」，固件是另一维度；
但它在界面上排在判定牌下面、图上面，比结论还显眼。识别不上就说「未确认」，不猜。

---

## 多层板（四层 / 六层）

**四层板能读、能判、能改，有真实样本为证；六层板没有真实样本，只用合成样本验过「层数没写死」。**

```bash
bash tools/fetch-4layer-sample.sh                     # 取官方四层参考板（294 器件）
python -m src.bench.multilayer samples/official-4layer/board/rev3-4layer
```

```
铜层　4 层　Top / Bottom / Inner1 / Inner2
　铜皮 L15：GND　　L16：5V
规模　295 器件 / 717 焊盘 / 74 网络 / 380 过孔 / 2475 走线段
连通　74 个网络　断 0　74 个网络全部连通
```

两层板上的旧判法（只认走线端点）在这块板上报了 **5 个假断路**；补齐四件事之后归零：
**内层铜皮（POUR）**、**过孔跨层**、**走线宽度**（0.1 mm 的间隙其实已压上）、**T 型接头**。
另外还踩到两个坑：铜皮的 y 与焊盘**不同向**、板框存在 OUTLINE 层的普通 POLY 里。
细节与证据见 [`docs/multilayer.md`](docs/multilayer.md)。

在四层板上换芯，晶振脚会遇到「用途相同、名字不同」（`OSC_IN/PD0` vs `PF0-OSCIN`），
所以补了一层**功能角色匹配**；凡是靠功能对上的，判定**降为 HOLD**，要人确认晶振负载电容等外围取值。

---

## 快速开始

> **第一次看这个项目，先读 [`docs/quickstart.md`](docs/quickstart.md)** —— 四步、五分钟、不需要 EDA 客户端也不需要 API key。

**核心模块只用 Python 标准库，跑离线自检不需要安装任何依赖。**

### 第一步 · 一条命令跑完全部可验证项

```bash
git clone https://github.com/1demon5/refit && cd refit
python -m src.demo
```

期望输出（约 2 秒，15 组 48 判项）：

```
【环境】                 lceda-pro / 工程目录 均为现场项，离线不判
【离线直读】             8 个工程 .eprj3 直读 vs 官方网表　零差异
【五案例 ECO】           case-a/b/c/d/e 计划外差异 0
【体检】                 注入缺陷 12/12（100%）　正常板误报 0 error
【约束保全】             五案例违反均为 0
【总线语义】             2 条 I²C 总线等价　3 个负例均判 FAIL
【多模型矩阵】           参照解零违规　三类错误解分别命中 G4/G2/G1
【三件套自洽】           v3 / caseA 四判项全过　合成负例被判 False（能报错）
【硬冲突拒绝】           封装不兼容 / 信号缺失 / 电源脚缺失　三类拒绝且无半成品
【Case A 换芯自证】       零意外差异
【像素级】               差异 0.35%　改动区域占 3.27%　其余 0 差异
【板框与接口开孔】        33.91×14.66 mm　J1 贴边无需开孔　6/6 独立坐标
【判据基准校验】          v3 已布线 DRC 通过 → 24 网络全通、断路 0
【解析器基准】            caseA 96/96 脚　读错 0　靠网表仲裁 0 脚
【引脚末端重合】          v3 与 CaseE 重合 0 处；caseA 修复后 J1.A5/U3.1 分属不同网络

判项 48（未判 2）　失败 0　耗时 ≈1.5s
总判定　PASS
```

> 离线模式读的是仓库内已存的原始数据（`evidence/`），验证的是**判定逻辑本身**。
> 评委拿到仓库就能跑，不需要 EDA 环境。

### 第二步 · 环境体检（可选，为现场模式准备）

```bash
python -m src.config
```

```
  [OK  ] Python      3.13.14
  [OK  ] lceda-pro   D://eda//lceda-pro//lceda-pro.exe
  [OK  ] 工程目录      ...\Documents\LCEDA-Pro\projects
```

缺哪项它会直接给出要设的环境变量：

```bash
set REFIT_PROJECTS=C://Users//<你>//Documents//LCEDA-Pro//projects
set REFIT_EDA_EXE=D://eda//lceda-pro//lceda-pro.exe
```

### 第三步 · 现场模式（需要运行中的 EDA 客户端）

```bash
# 先装嘉立创EDA 专业版客户端（必须客户端，浏览器版无 CLI），确认桥接：
lceda-pro doctor        # 期望 ok:true, connected:true, versionMatch:true

# 然后追加现场项：从客户端重新导出网表，与仓库存证比对
python -m src.demo --live
```

实测环境：`lceda-pro 4.1.126` / Windows / 半离线模式（`HALF_OFFLINE`）／耗时 20 秒。

### 离线直读（不启动客户端）

```bash
python -m src.ingest.esch <工程.eprj3> --compare evidence/w1/design.graph.json
```

`.eprj3` 是「JSON + 纯文本」的文件夹工程（官方 `eprj3-intro.md` 原话：*便于脚本和 AI 工具读写*）。
本模块直接解析源文件得到与网表**逐引脚一致**的语义图，八个测试工程已实测零差异。
详见 [`docs/offline-ingest.md`](docs/offline-ingest.md)。

### 离线渲染（不启动客户端出图）

```bash
python tools/view_export.py <工程目录> -o sheet.png --width 3000
```

用官方 `easyeda-viewer` 的离屏渲染：8 个文件的工程约 **1.5 秒**出图，不需要开 800MB 客户端。
同一引擎、同一尺寸、幂等 —— 所以**同一图页的两次导出可以逐像素相减**，这是 A13 的基础。

### 单模块用法

```bash
python -m src.verify.case_a            # Case A 自证（网表逐网络比对）
python -m src.verify.bom               # BOM 位号级比对
python -m src.verify.drc <工程.eprj3>   # 分页 DRC + 去重 + 错误/警告分类
python -m src.decide.pinmap            # 两颗料的引脚功能比对（48 脚）
python -m src.decide.peripheral --graph <图.json> --spec '{"crystal":{"cl_pf":8}}'
python -m src.health.inspect --graph <图.json>   # 电气裕量体检
python -m src.constraints.ledger build --graph <图.json> --out <账本.json>
python -m src.report.eco --all         # 重算五个案例的 ECO 变更单
python -m src.report.dashboard         # 把上面的结果渲染成单页看板 dashboard.html
python -m src.verify.pixel a.png b.png # 两张图纸渲染的逐像素比对
python -m src.verify.board <工程>    # 板框 / 开孔 / 接口是否贴边
python -m src.report.place <工程>    # 坐标文件（pick-and-place）生成与校验
python -m src.verify.connectivity <工程>  # 铜连通性：网表对 ≠ 铜连上
python -m src.verify.pinshort <工程>     # 引脚末端重合：原理图静默短路
python tools/view_export.py <工程> -o x.png --width 3000   # 官方查看器离屏渲染
```

完整复现步骤与预期结果见 [`docs/reproduce.md`](docs/reproduce.md)。


---

## 已验证的能力边界（重要）

本项目**不承诺全自动**。经过实测，嘉立创EDA CLI 的真实能力边界如下：

| 环节 | CLI 可用性 |
|---|---|
| 建工程 / 建图页 / 器件检索 / 放置 / 网络标签 / 原理图 DRC / 原理图渲染出图 | ✅ 全自动 |
| 原理图 → PCB 导入变更 | ⚠️ 必须人工确认 |
| 保存落盘 | ⚠️ 必须人工保存 |
| PCB 图元读写 / 自动布局布线 / 3D 渲染导出 / 制造文件导出 | ❌ 当前版本不可用 |

详见 [`docs/known-limits.md`](docs/known-limits.md)。**这个边界不是缺陷，而是本项目的设计输入**——原理图侧读/算/改/验全自动；PCB 侧**只读可查**（网表比对、铜连通、板框开孔、坐标文件），**写操作一律交给人**。

这也是 `python -m src.agent` **一个字节都不写你工程**的原因：`importChanges` 会返回 true 却零变更、保存要人工 Ctrl+S、`pcb_Primitive*.getAll` 直接抛 SDK 内部错误。沙盘在内存里推演完，落地由人按清单执行 —— 每一步人工动作都单独列出来，不混进自动结果里充数。

---

## 许可

MIT，见 [LICENSE](LICENSE)。
