# 复现指南（A12）

> 目标：**拿到仓库的人在干净环境下按本文跑完，能得到与验收表一致的结论。**
> 离线部分零第三方依赖、零外部服务、约 10 秒；现场部分需 EDA 客户端，约 20 秒。

---

## 一、离线复现（评委主要走这条）

```bash
git clone https://github.com/1demon5/refit
cd refit
python -m src.demo
```

**不需要**安装依赖、不需要 EDA 客户端、不需要任何环境变量。

期望输出：

```
====================================================================
Refit 全量自检（离线）
====================================================================

【环境】
  [PASS] Python      3.13.x
  [PASS] 依赖 numpy    已装        ← 核心模块其实不用，仅体检脚本探测
  [PASS] 依赖 pillow   已装        ← 同上，只有生成对比图用
  [ -- ] lceda-pro   ...（现场项，离线不判）
  [ -- ] 工程目录      ...（现场项，离线不判）
  [PASS] 证据文件        4/4

【五案例 ECO（拓扑/物料/语法/约束/语义）】
  [PASS] case-a  同封装换芯：TP4056 → TP4056(KTP)          拓扑√ 物料√ 语法√ 约束√ 语义√
  [PASS] case-b  换主控：CH32V203C8T6 → GD32F303CCT6      拓扑√ 物料√ 语法√ 约束√ 语义√
  [PASS] case-c  异引脚换主控：CH32V203C8T6 → GD32E230C8T6  拓扑√ 物料√ 语法√ 约束√ 语义√
  [PASS] case-e  接口换代：Micro-USB → Type-C（新增 2 颗）    拓扑√ 物料√ 语法√ 约束√ 语义√
  [PASS] case-d  外围重算：负载电容 15pF → 5.6pF            拓扑√ 物料- 语法- 约束√ 语义√

【体检（缺陷检出率 / 误报）】
  [PASS] 注入缺陷检出 12/12      100.0%（≥90%）
  [PASS] 正常板误报 0 项 error   （≤1/工程）

【约束保全（不可动项逐条校验）】
  [PASS] case-a  账本 3 条    违反 0
  [PASS] case-b  账本 7 条    违反 0
  [PASS] case-c  账本 7 条    违反 0
  [PASS] case-e  账本 2 条    违反 0
  [PASS] case-d  账本 10 条   违反 0

【总线语义（A7：挂载关系 / 上下拉归属）】
  [PASS] 正向：2 条总线（I2C1_SCL、I2C1_SDA）   等价
  [PASS] 负例 1：上拉换到另一个电压域（应被判 FAIL）   I2C1_SCL 上下拉归属变化：['R4@V33'] → ['R4@VBAT']
  [PASS] 负例 2：从设备脱离总线（应被判 FAIL）      I2C1_SCL 从设备变化：['U2'] → []
  [PASS] 负例 3：整条总线消失（应被判 FAIL）        总线消失：['I2C1_SDA']

【多模型矩阵（A9：评分器能否区分对错）】
  [PASS] 参照解（规则算法正解）应 PASS      零违规
  [PASS] 错误解「按脚号硬搬」应被判 FAIL     命中 G4，2 条违规
  [PASS] 错误解「编造不存在的脚」应被判 FAIL   命中 G2，1 条违规
  [PASS] 错误解「漏掉一个网络」应被判 FAIL    命中 G1，1 条违规

【Case A 换芯自证（仓库存证）】
  [PASS] 网表逐网络比对   零意外差异

====================================================================
判项 48（未判 2）　失败 0　耗时 1.3s
总判定　PASS
```

> 上面是**节选**（只留了五段）。想看 15 组 48 判项全文，直接跑 `python -m src.demo`；
> 想连单测和一个真实推演一起跑，用 `bash tools/reproduce.sh`（见下）。

#### 一条命令版

```bash
bash tools/reproduce.sh          # 48 判项 → 单测 308 条 → 删除 C5 的完整推演
bash tools/reproduce.sh --fast   # 只跑判项 + 推演，约 10 秒
```

脚本有一处老实交代：**4 组单测依赖两块官方样本（`samples/`，体积大没进仓库）**。
没有样本时脚本**跳过而不是报失败**，并打印取样本的两条命令：

```bash
bash tools/fetch-4layer-sample.sh && python tools/make-6layer-variant.py
```

另外，脚本把「删除 C5」的退出码 1 当预期结果 —— 它本来就该 `HOLD`（IC 脚边唯一的高频去耦被删）。
只有 2/3/4（`REFUSE` / `NEED_INFO` / `ERROR`）才记失败。

`未判 2` 是 EDA 客户端与工程目录两项——离线模式不需要它们，如实标为“未判”，不冒充通过。

> 注：`case-d` 的物料/语法显示为 `-`（未采集），因为该案例只换外围无源件、没导出 BOM 与换前 DRC。
> 这是**显式标注**，不是漏判；判定只用 3 项可判项。

---

## 二、自检不是“永远打印 PASS”——负向测试

评委最该怀疑的就是“你写个脚本永远输出 PASS”。所以下面是实测过的篡改测试：
把仓库复制一份，改坏一处数据，看自检是否真的报错。

| 篡改 | 期望 | 实测 |
|---|---|---|
| 把 `case-c` 换芯后网表里 `U1.23` 的 net 由 `GND` 清空 | 拓扑 FAIL | **FAIL**（拓扑×） |
| 把 `case-c` 换芯后图里整个 `GND` 网络删掉 | 约束 FAIL | **FAIL**（约束×，违反 1） |
| 把 `case-a` 的 BOM 里 `U3` 封装 `ESOP-8` 改成 `SOP-8` | 物料 FAIL | **FAIL**（物料×） |
| 把 `case-f` 的上拉 R4 另一端由 `V33` 挪到 `VBAT` | 总线 FAIL | **FAIL**（`R4@V33 → R4@VBAT`） |

复现方式（任选一条）：

```bash
# 复制一份，别动原仓库
python -c "import shutil;from pathlib import Path;shutil.copytree('refit','refit_bad',ignore=shutil.ignore_patterns('.git','_ref','__pycache__'))"
cd refit_bad

# 篡改：删掉 GND 网络
python -c "
import json
from pathlib import Path
p = Path('evidence/case-c/g_after.json')
g = json.loads(p.read_text(encoding='utf-8'))
g['nets'].pop('GND')
p.write_text(json.dumps(g, ensure_ascii=False), encoding='utf-8')
"
python -m src.demo     # 应输出 总判定 FAIL，并指出 case-c 约束×
```

> **这次负向测试抓到了一个真漏洞**：原 `eco.check_bom` 把「封装变化」混进普通字段变化里，
> 只要变化落在目标器件上就判通过——意味着**换芯时把封装换了也算 PASS**。
> 而“换芯不换板”的“不换板”恰恰体现在封装一字不改。
> 已修：封装变化单独判定，只有声明了 `bom_allow_fp`（接口换代）才放行。
> 这类漏洞靠正例测试永远发现不了，只能靠主动改坏数据。

---

## 三、现场复现（需要 EDA 客户端）

前置条件：

1. 安装**嘉立创EDA 专业版客户端**（浏览器版没有 CLI）。实测 `4.1.126`，要求 ≥`4.1.83`。
2. 客户端处于运行状态。
3. 本仓库的 12 个测试工程已在其工程目录下（`projects/`）。

```bash
# 1) 环境体检，缺什么它会直接告诉你该设哪个变量
python -m src.config

# 2) 现场模式：从客户端重新导出网表，与仓库存证比对
python -m src.demo --live
```

期望：Case A 那一节从“仓库存证”变成“现场导出”，结论仍为零意外差异。

若工程目录不在默认位置：

```bash
set REFIT_PROJECTS=C:\Users\<你>\Documents\LCEDA-Pro\projects
set REFIT_EDA_EXE=D:\eda\lceda-pro\lceda-pro.exe
```

**代码里没有任何机器相关绝对路径**——全仓库只有 `src/config.py` 定义探测顺序，
其余模块一律从这里取。这是为了“换台机器不改代码”。

---

## 四、工程清单（现场模式需要）

12 个测试工程，均在本机 EDA 工程目录下：

| 工程 | 角色 |
|---|---|
| `BREATH555v10` | 555 呼吸灯板（37 器件 / 25 网络），链路验证基线 |
| `REFITCaseA-base` | Case A 换芯前（同网格孪生基线） |
| `REFITCaseA` | Case A 换芯后（U3 = TP4056(KTP)） |
| `REFITCaseB0` / `REFITCaseB2` | Case B 换芯前 / 后（CH32V203 → GD32F303） |
| `REFITCaseC` | Case C 换芯后（CH32V203 → GD32E230，异引脚） |
| `REFITCaseD` / `REFITCaseD2` | Case D 含晶振夹具 / 干净复现（负载电容 15pF → 5.6pF） |
| `REFITCaseE0` / `REFITCaseE` | Case E 换前 / 换后（Micro-USB → Type-C） |
| `REFITCaseF` | Case F（CH32V203 + AT24C02 + 4.7k 上拉），换芯后已落盘为 GD32F303；换前网表存 `evidence/case-f/before.raw` |
| `BREATH555v4`–`v12` | 布局与连接方案的迭代过程（v10 为最终版） |

> 工程本身未入库（`.eprj3` 是目录型工程、含二进制源文件，且体积会随迭代膨胀）。
> 因此**离线模式读的是导出后的网表与 BOM 存证**，这些在 `evidence/` 里，已入库。
> 现场模式才需要上述工程。

---

## 五、逐案例详查

每个案例的目录里有两份文档：

| 文件 | 内容 |
|---|---|
| `cases/case-*/VERIFY.md` | 怎么验、判据是什么、期望值多少 |
| `cases/case-*/ECO.md` | 五类证据合一的变更单（自动生成，可重算） |

重算全部变更单：

```bash
python -m src.report.eco --all
```

它会读 `evidence/` 里的原始数据重新判定，不读任何"上次的结论"。

---

## 六、已知限制（复现前请先读）

- **体检的 100% 检出率要打折看**：缺陷集按已实现规则的判定模式构造，衡量「规则是否按设计触发」，
  不是「覆盖真实世界全部缺陷」。后者需第三方语料。
- **`diff_pair`（差分对）约束未被真实数据触发**：五个夹具板都没有 USB/CAN 差分对。
- **PCB 侧全部未做**：A3 的开孔与坐标、A6 的三件套自洽都依赖 PCB，而 CLI 读 PCB 图元
  在本版本（4.1.126）报内部错误 `Cannot read properties of null`。
- **A9 多模型矩阵为空**：需要真实调用 3 家模型，尚未执行。
