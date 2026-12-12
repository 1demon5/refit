# 写回副本：把判定落成一份能打开的工程

> 一句话：**原工程只读，改动只落在副本里，然后回读证明"除了该改的那几行，一个字没动"。**
> 代码：`src/emit/`。测试：`tests/test_emit.py`（12 条）。

## 1. 为什么要这一层

在这之前，这个产品的结论停在"判定 + 人工步骤"：说得对，但用户拿不到一份改好的工程。
挑战目标第 5 条（原理图 / PCB / BOM 三端联动）与第 7 条（交付可编辑新版工程 + ECO）
都要求"改完的东西在哪"。

写回的做法可以很粗暴（整份重新序列化一遍），也可以很克制（在原始行上定点改）。
这里选后者，因为**产品的承诺是"除预期改动外零差异"**——把 7.5 MB 的原理图重写一遍，
就算语义没错，行级差异也会是几万行，没人核得动，那句承诺就只剩嘴上。

## 2. 怎么用

```bash
# 改值（判定 GO 才写）
python -m src.agent -p <工程目录> --emit-copy build/copy-1 "把 C13 改成 1uF"

# 删除器件
python -m src.agent -p <工程目录> --emit-copy build/copy-2 "删除 R7"

# 批量改值
python -m src.agent -p <工程目录> --emit-copy build/copy-3 "把 100nF 的电容都改成 1uF"

# 判定是 HOLD 时：默认拒写；你看过了要改，才加 --emit-hold（等于签字）
python -m src.agent -p <工程目录> --emit-copy build/copy-4 --emit-hold "删除 LED5"

# 换型（只做同脚位换料；脚位要动就拒写）
python -m src.agent -p <工程目录> --emit-copy build/copy-5 --emit-hold "把 U1 换成 STM32F103C8T6"

# 覆盖上一次生成的副本（只允许覆盖"我们自己生成的"，靠 REFIT-CHANGES.json 认）
python -m src.agent -p <工程目录> --emit-copy build/copy-1 --emit-force "把 C13 改成 1uF"
```

产物：

```
<副本目录>/                     可编辑的工程（图纸、PCB、eprj3 索引全在）
<副本目录>/REFIT-CHANGES.md     变更单（给人看：改了什么、核对结果、还要人做什么）
<副本目录>/REFIT-CHANGES.json   变更单（给程序看/给别的 agent 消费）
```

## 3. 三道铁律（写在代码里，不靠人记）

1. **原工程只读**。只复制、不改。写完重算一次原工程哈希，与开始时不一致就报错。
2. **只做能证明的写回**。目前有「改值」「删除（单颗/批量）」「同脚位换料」三类；加器件、
   查询、**换脚位的换型**一律明说"没实现 / 做不到"，不硬来。换脚位要重画连线，猜一份
   符号定义会让工程在编辑器里打不开——那不是"能力不足"，是"猜错代价太大"。
3. **被拦下的不落地**。`REFUSE` / `NEED_INFO` 一律不写；`HOLD` 要 `--emit-hold` 显式签字。
   被拦下的句子连目标目录都不会创建（有测试钉住）。

## 4. 四层核对（每次写回都跑，逐层给数字）

| 层 | 查什么 | 判据 |
|---|---|---|
| 原工程 | 改前 / 改后两次快照哈希 | 必须相同（`project.snapshot` 逐文件 sha256） |
| 文件 | 行级差分：消失/新增的每一行 | 只允许「旧 Value 行 / 旧 Device 指针 / 换型改的型号·料号·厂商 / 计划删掉那几颗的记录」消失；只允许「对应的新行 / 复制出来的器件定义两行」新增。换型复制的定义块按**逐字节配额**核，不按字段猜 |
| 语义 | 副本读回来 vs 管线里的沙盘 `after` 图 | 器件集合、每颗的值/型号/封装、每条网络的成员，逐条相同 |
| PCB | 器件数与计划 | 只把"在 PCB 里真找到并删掉"的颗数算进预期；工程没有 PCB 时这一层标"不适用"而不是判失败 |

第 2 层用**行的多重集合差**，不按行号对齐：插入两行之后行号全错位，
`difflib` 会在"插入"和"替换"之间反复横跳（实测把 8 颗批量改值的克隆 DOCHEAD 报成"改动"）。

## 5. 四个必须知道的格式事实

### 5.1 `Value` 存在**器件定义**上，不在实例上

```
DEVICE 文档（一份定义，可能被 9 颗电容共用）
  └─ META.attributes.Value = "100nF"、Supplier Part = "C1525"、Manufacturer Part = ...
页面上的 COMPONENT
  └─ ATTR(Device) → 指向上面那份定义的 uuid
  └─ ATTR(Value)  → 显示值（与定义里的一致）
```

所以"改一颗 100nF 电容的值"正确做法是：**复制一份器件定义**（新 uuid）→ 改新定义里的
Value、清掉旧料的采购字段 → 把这一颗的 `Device` 指针指过去 → 顺手更新显示值。
只改显示值不改定义，编辑器一读还是旧值（实测：改完回读仍是 100nF）。

共用判断不能"边改边判"：批量改值时，前几颗指走之后，最后一颗会突然变成"只被自己用"，
按那个判断就地改，就会**把原定义改掉**（实测：原器件定义那一行凭空消失，文件级核对当场报错）。
所以这里一律复制，不就地改。

### 5.2 删器件只删器件记录

- 原理图：删 `COMPONENT` 行 + 挂在它下面的全部 `ATTR` 行（位号、型号、值…）。
- PCB：删 `COMPONENT`、`ATTR`、`PAD_NET`（`head.id = ["PAD_NET", 器件uuid, 序, 焊盘id]`）。
- **不删引线（WIRE/LINE），不删走线，不删焊盘定义**：引线属于页面、走线属于板、
  焊盘定义在封装里多颗共用。凭"这条线好像连着它"去删，就是在猜。

代价是板上会留下"孤儿铜"（有走线、焊盘不足 2 个）。变更单会把它们数出来、列出来，
但**不由我们删**。

### 5.3 改值后采购字段必须清空

旧定义里的 `Supplier Part`（C1525）、`LCSC Part Name`（100nF ±10% 16V）、`Description`、
`Datasheet` 描述的都是**原来那颗料**。值改了还留着它们，BOM 会照着旧料号下单——
那比留空更糟。所以复制出来的新定义只保留 Value、封装、符号、3D 模型这些结构性字段，
采购字段清空，变更单里写"料号待选（按新值 + 同封装）"。

### 5.4 PCB 侧换器件定义要改**两处**（换型才会踩到）

实测 PCB 里一颗器件有两份"身份"：

```
COMPONENT 行   → attrs.DeviceName = "{\"name\":\"CH32V203C8T6\",\"uuid\":\"1e01…\"}"  ← 内嵌 JSON 字符串
ATTR(Device) 行 → value = "1e01…"                                                   ← 与原理图同一个 uuid
```

只改 `ATTR(Device)`：定义指到了新料，板上显示的型号还是旧的。
只改 `DeviceName`：名字变了，定义指不到、BOM 也取不到新料。
两处必须一起改；文件级核对分别验这两行，且**封装 uuid、Unique ID、坐标、角度一格不许动**。
另外 PCB 的属性既有一份塞在 `COMPONENT.attrs` 里、又有一份独立 `ATTR` 行 —— 认结构别只认一处。

## 6. 实跑结果（2026-12-10，命令都可复跑）

### 6.1 改一颗：`把 C13 改成 1uF`（四层样本 294 器件）

```
副本工程　build\copy-c13　回读核对通过
　改值 C13：100nF → 1uF（料号待选）
　核对：原工程未动 True　文件级 True　语义 True　PCB True
　文件级：改 2 行、删 2 行、增 4 行
```

- 改 2 行 = 显示值 + `Device` 指针；删 2 行 = 这两行的旧内容；
  增 4 行 = 这两行的新内容 + 复制出来的器件定义（DOCHEAD + META）。
- 和 C13 共用同一份定义的另外 8 颗（C2/C4/C9/C10/C11/C12/C16/C17）**值仍是 100nF**。
  这是"改一颗"和"改一类"的分界线，有测试钉住。

### 6.2 删一颗：`删除 R7`

```
副本工程　build\copy-r7　回读核对通过
　删除 R7：原理图 29 行 / PCB 4 行
　核对：原工程未动 True　文件级 True　语义 True　PCB True
　文件级：改 0 行、删 33 行、增 0 行
```

- PCB 器件数 295 → 294。295 与图纸的 294 本来就差一颗：`U6` 在 PCB 里、图纸上没有
  （这类不一致单独能查，不归本次删除）。
- 引线 `WIRE`/`LINE` 的条数前后一致；板上那 9 段贴着焊盘的走线仍在，变更单点名要人删。

### 6.3 批量：`把 100nF 的电容都改成 1uF`

```
9 颗：C2、C4、C9、C10、C11、C12、C13、C16、C17
　核对：原工程未动 True　文件级 True　语义 True　PCB True
　文件级：改 18 行、删 18 行、增 36 行
```

9 颗 ×（改 2 行 + 增 4 行）。网络一根线没动（74 条网络成员逐条相同）。

### 6.4 真工程（不是样本）

| 工程 | 句子 | 结果 | 特点 |
|---|---|---|---|
| `REFITCaseA`（37 器件，PCB 里 0 个器件） | `把 R14 改成 10k` | 通过，改 2 / 删 2 / 增 4 | PCB 层标"不适用"，不判失败 |
| `BREATH555caseA`（3 页原理图，PCB 37 器件） | `把 R4 改成 100k` | 通过 | 器件在第 1 页，只动了那一个文件 |

### 6.5 换型：`把 U1 换成 STM32F103C8T6`（同脚位换料）

```
副本工程　build\copy-swap　回读核对通过
　换型 U1：CH32V203C8T6 → STM32F103C8T6（C3001172 → C8734）
　核对：原工程未动 True　文件级 True　语义 True　PCB True
　原理图：改 4 行、删 4 行、增 6 行　　PCB：改 2 行、删 2 行、增 4 行
　网络 74 条，成员逐条不变；器件 294 颗，一颗不少
```

能写回的前提只有一个，而且要先证：**网络成员一条都不变**。

- 改写的是「料」，不是「位子」：复制一份器件定义（新 uuid）、把 Manufacturer Part /
  Supplier Part 换成目标料、其余描述旧料的字段（内核 / 主频 / 容量 / 数据手册 / 立创分类）
  一律清空；符号 / 封装 / 3D 三个结构字段原样保留。
- 所以引脚位置一格未变，连线自然一条未动 —— 这是它能被证明的原因，也是它的边界。
- 共用同一份定义的 `U2`/`U3`（HT16K33A-28SOP）仍是原型号：复制定义的意义在这儿。
- PCB 侧改**两处**：`ATTR(Device)` 与 `COMPONENT.attrs.DeviceName`。只改一处会出现
  "原理图是新料、板上是旧料"的半成品。
- 判定不一定是 GO：换内核（RISC-V → Cortex-M3）时系统判定是 HOLD，必须 `--emit-hold`
  签字 —— 脚位兼容 ≠ 固件能跑。

反例（同一个工程，一句话之差）：

```
python -m src.agent -p samples/official-4layer/board/rev3-4layer \
    --emit-copy build/copy-gd32 --emit-hold "把 U1 换成 GD32E230C8T6"
→ 没写副本：这次换型会让 2 条网络的成员变掉：3V3、GND
```

GD32E230 少两个电源脚，这两条网络的成员会变 → 连线要重画。**拒绝时连副本目录都不建**，
不留半成品。

## 7. 还不够的地方（不藏）

- **不开 EDA 客户端，不跑官方 DRC**。DRC 在变更单里标"未采集"，不用空表冒充通过。
- **换脚位的换型不能写回**：脚位一挪，引线就悬空，重画连线属于重新布图。我们只做
  同脚位换料（网络成员零变化才动笔），异脚位只出重映射计划 + 人工步骤。
- **换型不换符号**：符号沿用源料的，所以页面上引脚名仍是原型号的写法。要换目标厂
  自己的符号，等于重画整片连线，这一步明确不做（变更单里写着）。
- **加器件不能写回**：要新建 COMPONENT + 符号引用 + 引脚/引线，位置与连线都得选。
- **BOM 不落盘**：EasyEDA Pro 的 BOM 是从工程导出的，没有独立的 BOM 文件；我们给的是
  "哪几行的料号必须换 + 换成什么规格"，不编造立创编号。
- **PCB 只删记录，不布线**：重布是另一个工具（`tools/draft-route.py`）出草稿，落盘由人做。
- **副本里会留下"没人用的旧器件定义"**：编辑器打开时一般会自己清理，不影响设计。

## 8. 这一层怎么被验证

```bash
python -m unittest tests.test_emit        # 16 条
```

钉住的都是真踩过的坑：

| 测试 | 钉住什么 |
|---|---|
| `test_revalue_touches_one_component_and_proves_it` | 改一颗不许连带改共用定义的其它 8 颗 |
| `test_batch_revalue_clones_one_definition_per_part` | 批量时每颗各复制一份，行数账对得上 |
| `test_removal_hits_both_sides_and_leaves_copper_alone` | 原理图 + PCB 都删，引线与走线一条不删 |
| `test_same_pinout_swap_keeps_every_net` | 换料不许动线：74 条网络成员逐条相同、共用的 U2/U3 不受牵连、PCB 两处都换 |
| `test_swap_that_moves_pins_is_refused_and_leaves_nothing` | 要动线的换型拒写，连副本目录都不建 |
| `test_clone_as_part_does_not_touch_the_shared_definition` | 换型复制定义时不改原定义，旧料规格字段一律清空 |
| `test_swap_is_a_noop_on_the_same_part` | 换成同一型号：说「不用换」，不产出空清单 |
| `test_clone_leaves_the_original_definition_alone` | 复制出的定义清掉旧采购字段，原定义不动 |
| `test_set_value_keeps_the_rest_of_the_line_byte_identical` | 只换一个字段，整行逐字节可比 |
| `test_pcb_component_removal_keeps_pads_and_tracks` | 焊盘定义与走线不许删 |
| `test_unplanned_change_is_caught` | 计划外的任何一行改动都会被判失败 |
| `test_hold_is_not_written_without_a_signature` | HOLD 不签字就不写，连目录都不建 |
| `test_unsupported_action_says_so_instead_of_guessing` | 加器件这类没做的动作用明说"没实现" |
| `test_copy_must_live_outside_the_source_project` | 副本不能放进原工程里 |
