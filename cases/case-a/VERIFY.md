# Case A 验收单｜换芯不换板

> 给评委：三种验证方式，由轻到重。**方式一不需要任何命令**，看完就能下判断；方式二一条命令出数字；方式三可复现整个换芯动作。
>
> 判定标准只有一个：**换掉一颗料，其余拓扑一个引脚都不能变。**

---

## 方式一 · 目视（约 3 分钟，不用命令行）

### 1. 看对比图

打开 `cases/case-a/case-a-compare.png`：

| 面板 | 应当看到 |
|---|---|
| 左（换芯前） | `U3 = TP4056`，立创编号 `C9900002169`，引脚 1 名称 `TEMP` |
| 右（换芯后） | `U3 = TP4056(KTP)`，立创编号 `C54176825`，引脚 1 名称 `Ts` |
| 其余 | 两个面板里其它器件、导线、网络名逐一对得上 |

红框圈住的就是唯一改动点。

### 2. 自己在客户端里核对（推荐，最直接）

客户端左侧工程树打开下面两个工程，各看 `Board1 → Schematic1 → P1`：

| 工程 | 该工程代表 |
|---|---|
| `BREATH555v10` | **换芯前**：U3 是 TP4056 |
| `REFITCaseA` | **换芯后**：U3 是 TP4056(KTP) |

工程路径：

```
C:\Users\Administrator\Documents\LCEDA-Pro\projects\BREATH555v10\BREATH555v10.eprj3
C:\Users\Administrator\Documents\LCEDA-Pro\projects\REFITCaseA\REFITCaseA.eprj3
```

看三处即可：

1. **U3 的型号文字**——一个写 `TP4056`，一个写 `TP4056(KTP)`
2. **U3 的引脚 1 名称**——一个 `TEMP`，一个 `Ts`
3. **U3 周围 9 根引出线的网络名**——`GND / VBUS / VBAT / N_PROG / N_CHG / N_STD / N_CC1 / N_CC2 / GND`，两边完全一样

> 说明：换芯后 U3 整体右移了 120 个单位。原因是新器件的**符号引脚几何**与旧器件不同，原地重放会把新引脚压到别人的导线上（见下方「为什么必须挪位置」）。挪动只影响外观，不影响拓扑。

---

## 方式二 · 一条命令自证（约 1 分钟，需要命令行）

在项目根目录执行：

```bash
cd D:\refit
python -m src.verify.case_a
```

它会现场从两个工程各导出一次网表（走真实 EDA CLI，不读缓存文件），逐网络比对引脚成员。

**期望输出**：

```
器件数　　 换芯前 37　换芯后 37
网络数　　 换芯前 25　换芯后 25
成员有差异的网络　0 个（无）

目标器件 U3
    换芯前：TP4056　LCSC C9900002169　封装 ESOP-8　9 脚
    换芯后：TP4056(KTP)　LCSC C54176825　封装 ESOP-8　9 脚
    引脚名变化：{'1': ('TEMP', 'Ts')}

未连接引脚（换芯后）：['U2.5']

====================================================
判定：PASS　换芯不换板（零意外差异）
```

不想连客户端时用离线模式（比对仓库内已存的两份网表）：

```bash
python -m src.verify.case_a --offline
```

---

## 方式三 · 复现换芯动作

```bash
# 1) 从换芯前工程导出网表，建语义图（得到 U3 的 9 个引脚及其网络）
python src/ingest/build_graph.py evidence/case-a/netlist_before.raw \
       -o evidence/case-a/graph_before.json --expect-components 37 --expect-nets 25

# 2) 执行换芯（删旧 → 碰撞感知放置 → 按原网络逐脚重连）
#    这一步由 src/decide/replace.js 完成，调用方式见 src/decide/replace.js 头部注释

# 3) 再导网表、再建图、逐网络比对
python -m src.verify.case_a --offline
```

---

## 判据（全部满足才算 PASS）

| # | 判据 | 本次结果 |
|---|---|---|
| 1 | 两工程器件数相同 | 37 / 37 ✅ |
| 2 | 网络名集合完全相同 | 25 / 25 ✅ |
| 3 | **每个网络的引脚成员集合完全相同** | 差异 0 个 ✅ |
| 4 | 无单引脚网络 | 0 ✅ |
| 5 | 目标器件料号已变（证明确实换了） | C9900002169 → C54176825 ✅ |
| 6 | 目标器件封装未变（证明确实没换板） | ESOP-8 → ESOP-8 ✅ |
| 7 | 目标器件引脚数未变（证明物理兼容） | 9 → 9 ✅ |
| 8 | **原理图 DRC 错误数 = 0** | 0 ✅ |
| 9 | **DRC 条目前后完全一致（不引入新问题）** | 换芯前后均 2 条同类警告 ✅ |
| 10 | **BOM 位号集合不变** | 37 个位号，完全一致 ✅ |
| 11 | **BOM 仅目标器件字段变化** | 16 行中只有 U3 的 4 个字段变了 ✅ |

引脚名 `TEMP → Ts` 是两者对同一功能的命名差异（都是温度检测脚），不构成电气变化，故列出但不算失败项。

---

## BOM 导出（料号变更的文件级证据）

原理图 DRC 和网表只能证明「连线没变」，证明不了「料真的换了」。BOM 是第三份证据：**它能落成文件，评委可以直接打开看**。

```bash
cd D://refit
python -m src.verify.bom
```

**期望输出**：

```
BOM 行数　换芯前 16　换芯后 16
位号数　　换芯前 37　换芯后 37
位号集合　完全一致

字段差异：
    U3     Comment            TP4056  →  TP4056(KTP)
    U3     Manufacturer Part  TP4056  →  TP4056(KTP)
    U3     Manufacturer         →  KTP(科泰普)
    U3     Supplier Part      C9900002169  →  C54176825

====================================================
判定：PASS　料号已换，其余 BOM 字段零变化
```

### 原始文件（可直接打开核对）

| 文件 | 内容 |
|---|---|
| `evidence/case-a/bom/before.csv` | 换芯前 BOM，16 行 / 37 位号 |
| `evidence/case-a/bom/after.csv` | 换芯后 BOM，16 行 / 37 位号 |

U3 那一行（tab 分隔，与 EDA 导出格式一致）：

```
换芯前：16  1  TP4056      U3  ESOP-8_L4.9-W3.9-P1.27-LS6.0-BL-EP    TP4056      C9900002169  LCSC
换芯后：16  1  TP4056(KTP) U3  ESOP-8_L4.9-W3.9-P1.27-LS6.0-BL-EP    TP4056(KTP) KTP(科泰普)  C54176825  LCSC
```

**看两处就够**：第 4 列封装字符串**一字未改**（既没换封装也没换焊盘），第 9 列立创编号**变了**。

### 这是原理图 BOM，不是 PCB BOM

`sch_ManufactureData.getBomFile` 从原理图源数据生成，16 行是**按型号+封装分组后的行数**（37 个位号合并成 16 行）。所以判据是「位号集合一致 + 只有目标器件字段变」，而不是「行数不变」。

### 踩坑（已写进 known-limits）

`getBomFile` 是**位置参数**：`getBomFile('bom','csv')`。传对象 `{fileName,fileType}` 不会报错，而是返回一个 **9 字节、内容为 `"undefined"` 的假文件**，文件名变成 `[object Object].xlsx`。这是本项目第 8 个「假成功」——**必须校验文件体积和内容，不能看有没有返回值**。`src/verify/bom.py` 已加 `size < 100` 与 `text === 'undefined'` 双重拦截。

---

## DRC 结果（同网格孪生对照）

换芯前用 `BREATH555v10` 对照并不干净——它是 105/72 网格，会额外报 49 条「不在格点」。
所以我另建了一个**与换芯后完全同网格的孪生基线** `REFITCaseA-base`（同一构建脚本、同一排布、U3 仍是 TP4056），前后才可比。

| 工程 | 角色 | 错误 | 警告 | 警告构成 |
|---|---|---|---|---|
| `REFITCaseA-base` | 换芯前（同网格） | **0** | 2 | `ATTRMATCHCODE` ×1、`CHECKFLOATPIN` ×1 |
| `REFITCaseA` | 换芯后 | **0** | 2 | `ATTRMATCHCODE` ×1、`CHECKFLOATPIN` ×1 |
| `BREATH555v10` | 旧基线（105/72 网格） | 0 | 51 | 另有 49 条 `NETOBJECTONGRID`（与换芯无关） |

两条警告的性质：

- `ATTRMATCHCODE`：R13/C3/C4 等物料属性未与库同步，导 BOM 前在封装管理器同步一次即可，**不是电气问题**
- `CHECKFLOATPIN`：`U2.5 (CONT)` 有意悬空——TLC555 内部 5k+5k 分压已给 2/3 VDD，不外接也能工作

自己跑：

```bash
python -m src.verify.drc "C:/Users/Administrator/Documents/LCEDA-Pro/projects/REFITCaseA-base/REFITCaseA-base.eprj3"
python -m src.verify.drc "C:/Users/Administrator/Documents/LCEDA-Pro/projects/REFITCaseA/REFITCaseA.eprj3"
```

判定：**换芯没有引入任何新的 DRC 条目，错误数两侧均为 0。**

> 踩坑记录：`sch_Drc.check` 会把整份原理图的检查结果**按图页重复返回**（3 个图页 → 3 份）。`src/verify/drc.py` 已按 `(类型, 规则, 涉及器件)` 去重，否则会把 2 条误读成 6 条。

---

## 为什么必须挪位置（这条是本项目的核心发现之一）

第一版实现是「删旧 → **同坐标**放新 → 逐脚重连」，结果网表被污染：

| 网络 | 差异 |
|---|---|
| GND | 丢了 U3.1 |
| N_CC1 | 多了 U3.1 |
| N_PROG | 丢了 U3.2 |
| VBUS | 多了 U3.2 |

根因：**封装相同 ≠ 符号相同**。不同厂家的 TP4056 封装完全一致（都是 ESOP-8、焊盘一样），但**原理图符号的引脚分布不一样**。原地重放后，新器件的引脚正好落在别的器件导线端点上，被吸进别人的网络。

修复后改为**碰撞感知放置**：放置前收集其他全部器件的引脚坐标，按 0 / ±120 / ±240 … 逐个偏移试探，要求新器件每个引脚与已有引脚距离 ≥ 8，找到空位才落，否则拒绝执行。本次实测选中的偏移是 **(+120, 0)**。

> 这正是 Refit 方案里「硬冲突必须拒绝执行，不做尽力而为的硬改」的第一个真实实例——只不过这次冲突是**符号几何**冲突，不是引脚功能冲突。

---

## 已知限制（不影响本次判定，但应当知道）

| 项 | 情况 |
|---|---|
| 原理图截图 | `getCurrentRenderedAreaImage` 在 headless 会话返回**缓存帧**，改内容后不一定刷新；两次取图缩放也可能不同。所以对比图是"两张独立取图 + 裁剪对齐"，不是同一帧的像素相减。**判定依据是网表比对，不是像素差。** |
| 图页尺寸 | `modifySchematicPageTitleBlock` 改不动图页尺寸（7 种参数形状均返回 ok 但值不变），所以本工程固定 A4。 |
| 图页数量 | `createSchematicPage` 返回 undefined 但可能成功，必须回读工程树确认；多页构建不稳，本工程采用单页 A4 排布。 |
| DRC | 本次未跑原理图 DRC（ACCEPTANCE 里 A1 的 DRC 子项仍是待办）。拓扑正确 ≠ DRC 归零，两者要分开验。 |

---

## 一句话结论

**U3 从 TP4056 换成 TP4056(KTP)，料号变了、封装没变、9 个脚接的网络一个都没变——37 器件 / 25 网络 / 97 引脚逐引脚零差异。**

这就是「换芯不换板」在本项目里的可验收定义。
