# Refit · 换芯不换板

> **约束保全式工程改版 Agent** —— 在已锁定的约束下换芯：器件换型、引脚重映射、三端联动、ECO 输出，**自证"除预期改动外零差异"**。

`#嘉立创EDA CLI API AI硬件开发工具生态热身赛`

**参赛赛道**：AI Agent 赛道　|　**展示页**：[1demon5.github.io/refit](https://1demon5.github.io/refit/)　|　**立项时间**：2026-12-03　|　**一句话**：别人做"能不能画出来"，我们做"改完怎么证明没改坏"。

---

## 为什么做这个

硬件改版（主控缺货换型、接口换代、降本换料）是每个硬件团队的高频动作，但工具链几乎空白。

- EDA 的"更新 PCB"只做三端同步，**不回答"该改什么"**
- 改完**没人能证明"除了预期改动别处没动"**
- 更隐蔽的是改版引入的新隐患（换了 LDO 去耦没跟着改、上拉接到另一个电压域），**语法级 ERC 查不出**，打样回来才炸

现有工具要么做"从零生成"，要么只做"改完之后跑一遍 DRC"。真实改版的难点是**约束保全**，不是生成；DRC 绿也不等于板子对。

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
├── ACCEPTANCE.md          目标验收表（A1–A11）
├── docs/
│   ├── cli-notes.md       嘉立创EDA CLI 实测笔记（命令面 / 坑 / API 可用性矩阵）
│   ├── known-limits.md    能力边界（哪些能自动化、哪些不能）
│   └── devlog.md          开发日志（连续记录）
├── cases/
│   └── 555-board-test/    链路验证用例：全自动生成 555 呼吸灯板原理图
├── compat/
│   └── matrix.csv         多模型兼容性矩阵（模板）
├── fixtures/              可跑通的 .eprj3 工程（REFITCaseE 含真实 PCB）
├── src/                   核心代码（W2 起填充）
├── rules/                 体检规则定义 R1–R6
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

验收表见 [`ACCEPTANCE.md`](ACCEPTANCE.md)：**13 项全过（A1~A13），无部分项**。demo 判项口径：46 已判全绿 + 2 项现场项（EDA 客户端 / 工程目录）离线不判。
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

## 快速开始

> **第一次看这个项目，先读 [`docs/quickstart.md`](docs/quickstart.md)** —— 四步、五分钟、不需要 EDA 客户端也不需要 API key。

## 快速开始

**核心模块只用 Python 标准库，跑离线自检不需要安装任何依赖。**

### 第一步 · 一条命令跑完全部可验证项

```bash
git clone https://github.com/1demon5/refit && cd refit
python -m src.demo
```

期望输出（约 10 秒）：

```
【环境】            Python 3.13 / pillow 已装 / 证据文件 4/4
【五案例 ECO】      case-a PASS · case-b PASS · case-c PASS · case-e PASS · case-d PASS
【体检】            注入缺陷检出 12/12（100%）；正常板误报 0 项 error
【约束保全】        五案例违反均为 0
【总线语义】        2 条 I²C 总线等价；3 个负例均被判 FAIL
【多模型矩阵】      参照解 PASS；三类错误解均被判 FAIL
【三件套自洽】      v3 四判项全过；caseA 被判不同步（真实负例）
【硬冲突拒绝】      封装不兼容 / 信号缺失 / 电源脚缺失，三类均拒绝且不留半成品
【Case A 换芯自证】  零意外差异

判项 48（未判 2）　失败 0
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

详见 [`docs/known-limits.md`](docs/known-limits.md)。**这个边界不是缺陷，而是本项目的设计输入**——Agent 专注原理图级的读/算/改/验，PCB 与制造交给人。

---

## 许可

MIT，见 [LICENSE](LICENSE)。
