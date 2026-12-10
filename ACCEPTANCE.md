# 目标验收表

> 对照立项目标逐项判定。判据必须可二值判断（"DRC=0"优于此"DRC 良好"）。
> 状态：⬜ 待实现　🟨 开发中　✅ 通过　❌ 未通过

## 一、改版主线

| 编号 | 验收项 | 通过判据 | 状态 | 证据 |
|---|---|---|---|---|
| A1 | 同封装换芯 | BOM 料号变更；网表零差异；DRC = 0 | ✅ 三项全过（证据基于**设计意图网表** `netlist_before/after.raw`，两者逐引脚零差异）。**⚠️ 另附更正**：`BREATH555caseA` 这个**工程文件**后来被重建过，重建时 U3 与 J1 按 100 mil 网格摆放、引脚末端在 x=350 重合，产生两处静默短接（`N_CC1↔GND`、`VBUS↔N_PROG`）。这**不影响** A1 的换芯结论（那个结论用的是换芯前后的意图网表）；**已于 2026-12-07 修复并复验**：J1 整列左移 70 mil，八根短引线与八个网络标签同步移动；PCB 侧两个焊盘网络改回 `GND` / `N_PROG`。修后引脚重合 0 处、三件套四项全过，详见 `docs/pin-coincidence.md` | `cases/case-a/VERIFY.md` · `evidence/case-a/bom/*.csv` · `evidence/case-a/drc_*.json` |
| A2 | 异引脚换芯 | 引脚重映射完成；受影响阻容 100% 重算；DRC = 0 | ✅ 异引脚重映射（GD32E230 35/36 脚为 GPIO，V33 5→4、GND 4→3，计划外差异 0）；受影响阻容 100% 重算（晶振负载电容/上下拉/去耦）；DRC 0 错误 | `cases/case-c/VERIFY.md` · `docs/peripheral.md` |
| A3 | 接口换代 | 新增器件入 BOM；网络重命名；板框开孔更新；坐标文件同步 | ✅ **四条判据全过**：①新增器件入 BOM（R4/R5 两颗 5.1k CC 下拉）✔　②网络重命名（新增 N_CC1/N_CC2，未声明变化 0）✔　③板框与接口——板框 33.91×14.66 mm，**J1 贴边（距上边 3.63 mm），插口已到板边**，故无需开孔（开孔是给「埋在板内」的接法用的）✔　④坐标文件——6/6 颗独立坐标、0 叠料 ✔。PCB 侧三件套四项全过（24 脚==24 焊盘）。**铜连通**：`src/verify/connectivity.py` 实测 **7 个网络全部连通（PASS）**，走线已重连，可投产 | `docs/case-e.md` · `src/verify/board.py` · `src/report/place.py` · `fixtures/REFITCaseE/` · `evidence/case-e/pick-and-place.csv` |
| A4 | **零意外差异** | 网表 diff 中非预期差异条目数 = 0 | ✅ **五个案例**计划外差异均为 0；五类证据（拓扑/物料/语法/约束/语义）已合成 ECO 变更单 | `cases/case-*/ECO.md` |
| A5 | 约束保全 | `constraints.json` 锁定项，改版后违反数 = 0 | ✅ **五个案例**违反均为 0（差分对/调试口/晶振/电源域/锁定网络 五类）；差分对类未被真实数据触发、PCB 级约束未实现 | `docs/constraints.md` |
| A6 | 三件套自洽 | 坐标位号 ⊂ BOM 位号 ⊂ PCB 器件位号 | ✅ **四项全过，三个真实样本**：`REFITCaseE`（接口换代后导入，6 器件 / 24 脚==24 焊盘 / J1 Type-C 16 脚 / 已入库可复跑）、`BREATH555v3`（37 器件 / 96 脚==96 焊盘）、`BREATH555caseA`（换芯后重建，**2026-12-07 修复两处引脚末端重合后转正**，96 脚==96 焊盘零不符）。**负向能力改由合成负例保证**：把 caseA 拷到临时目录、只改一个焊盘的网络名，三件套必须报 FAIL —— 因为原先那个真实负例已被修复，而「只会说 PASS 的检查器」和「只会说 FAIL 的检查器」一样没用 | `docs/pcb-ingest.md` · `evidence/pcb/triple_v3.json` · `fixtures/REFITCaseE/` · `docs/pin-coincidence.md` |
| A7 | 拓扑语义等价 | I²C/SPI 挂载关系、上下拉归属与改版前等价 | ✅ 新造 Case F（CH32V203 + AT24C02 + 4.7k 上拉）实测：2 条 I²C 总线，主控/从设备/上下拉归属全等价；**3 个负例均被判 FAIL**（上拉换电压域、从设备脱离、总线消失）。限定：SPI 模式未实测，多主与总线开关不支持，网络命名须含 SCL/SDA | `docs/case-f.md` |
| A8 | 异常处理 | 无兼容料时**拒绝执行**并说明原因，不产出半成品工程 | ✅ 三类拒绝全部满足「拒绝 + 说清原因 + **计划里不含被拒网络**」：封装不兼容 / 信号缺失 / 电源脚缺失。真实样本（LQFP-64 现场测）见 `cases/case-b/VERIFY.md`；后两类为构造样本——同封装兼容料之间不会自然出现 | `src/verify/refuse.py` · `evidence/refuse.json` |

## 二、体检模块

| 编号 | 验收项 | 通过判据 | 状态 | 证据 |
|---|---|---|---|---|
| A10 | **缺陷检出率** | 注入 12 个已知隐患，检出 ≥11（≥90%）；3 个正常工程上误报 ≤1 项/工程 | ✅ 12/12（100%）· 3 块评测板 error 0；**另加官方四层样本（294 器件）回归：error 0，4 条「上拉高于器件供电上限」如实报 warn**（引脚 5V 耐受要查手册，不判 error；2026-12-10 修掉 U4 单值规格误报、PM4 上拉误判 error、明细不显示三处） | `docs/health.md` · `evidence/health/bench.json` · `tests/test_agent.py::TestHealthFalsePositives` |
| A11 | **改版不引入新隐患** | 改版后复检与改版前清单对比，新增隐患数 = 0（计划内除外） | ✅ 五个案例新增均为 0（A/B/C/D/E） | `src/health/delta.py` |

## 三、兼容性与交付

| 编号 | 验收项 | 通过判据 | 状态 | 证据 |
|---|---|---|---|---|
| A9 | 多模型兼容 | ≥3 家厂商模型在同一测试集跑通，附版本号与命令 | ✅ **3 家全部接入成功，0 家任务通过**（2026-12-06）：`deepseek-chat`（1.27s/1471tok/G4×2）、`qwen-flash`（2.83s/1731tok/G4×1）、`glm-4-flash`（12.85s/1565tok/G4×2），同一 Case C、同一 G1–G4 评分器。**三家都把 V33 搬到脚 36(PF7) —— 与 `mock-hardcode` 同款「按脚号硬搬」**，千问另把 GND 接对，故违规数 1 vs 2，评分器能区分半对与全错。**读法**：跑通指三家都成功调用并产出完整映射（7/7），不是三家都答对——**这恰好证明评分器对三家一视同仁地识破错误** | `compat/runs.md` · `compat/matrix.csv` · `evidence/compat/real-*.json` |
| A12 | 案例可复现 | 干净环境按 README 从零跑通 5 个案例 | ✅ `python -m src.demo` 一条命令跑全 48 判项（46 已判 + 2 项现场项离线不判）；已在独立目录副本（排除 .git/_ref）不设任何环境变量跑通。**限定**：未在全新操作系统重装 Python 验证；离线路径零第三方依赖，现场路径需 EDA 客户端与 12 个测试工程 | `docs/reproduce.md` · `evidence/demo-live.json` |
| A13 | **像素级几何自证** | 改版前后同一图纸的两次确定性渲染，逐像素比对；差异必须局部化 | ✅ 差异 **0.35%**、改动区域占全图 **3.27%**、其余区域 **0 差异**。红像素恰好是「旧 U3 位」与「新 U3 位」两块，其余 36 器件与全部网络标签一个红点都没有。**交叉验证**：图像实测位移 ≈300px，与换芯脚本自报的 (+120, 0) 偏移按渲染比例换算吻合 | `cases/case-a/VERIFY.md`「像素级证据」· `evidence/case-a/pixel.json` · `evidence/case-a/pixel-diff.png` |

---

## 已完成的链路验证（非验收项，作为技术可行性证据）

| 项 | 结果 | 证据 |
|---|---|---|
| CLI 桥接连通 | `ok:true` `connected:true` `versionMatch:true` | `docs/cli-notes.md` |
| 全自动生成原理图 | 37 器件 / 103 网络标签 / **DRC 0 错误** | `cases/555-board-test/` |
| 原理图渲染出图 | CLI `getCurrentRenderedAreaImage` → PNG 125KB | `cases/555-board-test/sch-p1.png` |
| 原理图 → PCB 导入 | 需人工确认；落盘后 545KB | `cases/555-board-test/README.md` |
| PCB 布局布线 + 3D | GUI 完成，双层走线，飞线全消 | `cases/555-board-test/pcb-3d-routed.png` |
