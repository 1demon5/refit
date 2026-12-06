# PCB 离线直读与三件套自洽（A6）

> 昨晚的结论是「PCB 图元读写 ❌ SDK bug，只能等 GUI」。
> 今天验证：**`.epcb2` 和 `.esch2` 是同一种逐行 JSON**，source 层一直在盘上，
> 我们一直读的是 canvas 层。A6 可以判定，且全程离线。

---

## 一、`.epcb2` 的结构

以 `BREATH555v3` 为例（2273 行 / 532 KB）：

| 记录 | 数量 | 内容 |
|---|---|---|
| `LINE` | 349（PCB 段） | 走线线段 |
| `ATTR` | 112 | 器件属性（Designator / Footprint / Device） |
| `COMPONENT` | 37 | 板上器件，body 含 x / y / angle |
| `NET` | 33 | 网络定义，`head.id = ["NET", 网络名]` |
| `VIA` | 32 | 过孔，含 `netName` 与孔径 |
| `PAD` | 42 | **在 FOOTPRINT 段**——封装模板里的焊盘 |
| `PAD_NET` | 97 | **在 PCB 段**——板上焊盘绑定的网络 |
| `PRIMITIVE` | 52 | 其它图元 |

文件同样是**多文档容器**：`DOCHEAD` 43 个 = `SYMBOL 16` + `DEVICE 16` + `FOOTPRINT 10` + `PCB 1`。

---

## 二、数据链路

```
COMPONENT（PCB 段）
    head.id            = 器件 uuid
    attrs.Unique ID    = gge16        ← 与原理图同一颗器件的 Unique ID 相同
    ATTR(parentId)     = Designator / Footprint / Device

PAD_NET（PCB 段）
    head.id = ["PAD_NET", 器件uuid, <序号>, 焊盘id]
    body.padNet = 网络名

PAD（FOOTPRINT 段，注意不在 PCB 段）
    head.id = 焊盘 id（如 e15）
    body.num = 焊盘号（如 "2"）
    ATTR(parentId) = Pin Number / Pin Name
```

要拿到「位号 + 焊盘号 + 网络」，必须走这样一条链：

```
PAD_NET 的器件 uuid → COMPONENT → ATTR.Footprint（封装 uuid）
                   → 到那个 FOOTPRINT 段里按 焊盘id 查 PAD → 焊盘号
```

**不能直接用焊盘 id 建全局索引**——多个封装都有 `e15`，且同一封装被多个器件复用时
它们的 `PAD_NET` 引用同一批焊盘 id。

---

## 三、三个坑（都在实测中踩到）

**坑 1｜`head.id` 有时是字符串化的 JSON 数组**

```
"id": "[\"PAD_NET\",\"a89062dc...\",\"2\",\"e15\"]"
```

不是数组，是**字符串**。不二次 `json.loads`，后续所有匹配全部落空——
表现为「C1 明明有 PAD_NET 记录，过滤结果却是空」。

**坑 2｜用「焊盘 id → 网络名」的字典会互相覆盖**

同封装多器件（C1/C3 都用同一个 0805 封装）引用同一批焊盘 id。
第一版用字典，97 条 `PAD_NET` 只剩 25 条。改成 `(器件uuid, 焊盘id, 网络名)` 的列表后恢复 97。

**坑 3｜`PAD` 在 `FOOTPRINT` 段，不在 `PCB` 段**

板上焊盘（`PAD_NET`）与封装模板焊盘（`PAD`）是两套记录，必须用器件的
`Footprint` 属性把两者接起来。

> 三个坑的共同点：**同一个标识符在不同作用域里指不同东西**。
> 这和 `.esch2` 那边「id 只在文档内唯一」是同一类问题。

---

## 四、A6 判定：比原方案更严

原判据：*坐标位号 ⊂ BOM 位号 ⊂ PCB 器件位号*（只比位号集合）。
本模块加了两项实质校验：

| 编号 | 判据 | 为什么加 |
|---|---|---|
| **T1** | 位号集合：原理图 **==** PCB（双向） | 原判据只要求包含，会漏掉"PCB 多了没人认领的器件" |
| **T2** | BOM 位号 ⊂ 原理图位号 | BOM 本就由原理图的 `Add into BOM` 生成，可离线判定 |
| **T3** | **连线一致**：原理图每个有网络的引脚，在 PCB 上必须同名同网络 | 只比位号时，"位号对了但线接错了"查不出来 |
| **T4** | **Unique ID 一致** | 证明是同一实体，而不是"位号被复用、实际另放了一颗" |

### 实跑：`BREATH555v3`（做过 PCB 导入与布线）

```
[PASS] T1 位号集合      原理图 37｜PCB 37
[PASS] T2 BOM 归属      BOM 37（按 Add into BOM 标记）｜未入 BOM：无
[PASS] T4 Unique ID     比对 37 颗｜不一致 0
[PASS] T3 连线一致      原理图 96 脚｜PCB 96 焊盘｜仅原理图 无｜仅 PCB 无｜网络不符 0

判项 4　判定：PASS　三件套自洽
```

**96 个有网络的引脚，在 PCB 上逐个对上，零差异。** 这不是"文件写进去了"，是"两端数据一致"。

### 负向：`BREATH555caseA`（真实的，不是人造的）

这个工程的 PCB 是从 v3 复制过来的，而原理图后来被重建过：

```
[FAIL] T3 连线一致   原理图 91 脚｜PCB 96 焊盘
                     仅 PCB 有 ['J1.A5', 'J1.A9', 'U3.1', 'U3.2', 'U3.3']
```

**判据抓到了一块真实的"PCB 与原理图不同步"的板。** 这比任何人为构造的负例都有说服力
——它证明 T3 不是摆设。

`python -m src.demo` 会同时跑这两个：v3 期望 PASS、caseA 期望 FAIL，任一条不符即整体失败。

### 空工程不能判 PASS

顺带修掉一个判据漏洞：`BREATH555v9` / `REFITCaseA0` 原理图 0 器件、PCB 0 器件，
两个空集合相等 → 第一版判 PASS。

**空集合相等不是"自洽"，是"没东西可判"。** 已加前置：任一侧为空则判 `None`（不可判），
既不算通过也不算失败。

---

## 五、对能力边界的更正

`docs/known-limits.md` 里原先写着：

> PCB 图元读写 / 自动布局布线 / 3D 渲染导出 / 制造文件导出　❌ 当前版本不可用

现在要拆开：

| 项 | 更正后 |
|---|---|
| **读** PCB 器件 / 焊盘 / 网络 / 走线 / 过孔 | ✅ **可以**，`src/ingest/epcb.py`，离线 |
| **PCB 平面图渲染出图** | ✅ **可以**，`tools/view_export.py`，离屏 1.6 秒（见下节） |
| 写 PCB（挪器件、改走线） | ❌ 未验证（`.epcb2` 是纯文本，理论上可写，但没有回读验证的路径） |
| 自动布局 / 布线 | ❌ 需要渲染上下文与 canvas 接口 |
| 3D 渲染导出 | ❌ `exportImage` 在 headless 下返回 null |
| 制造文件（Gerber / ODB++） | ❌ `getManufactureData` 只对私有化部署开放 |

**"读"这一格从 ❌ 改成 ✅，是本轮最实质的边界修正。**

### 补记（2026-12-06 晚）：平面图渲染也打通了

同一套 `easyeda-viewer` 离屏渲染，传 `--doc PCB` 即可：

```bash
python tools/view_export.py <工程.eprj3> -o pcb.png --doc PCB --width 2200
```

`BREATH555v3` 实测：6 个文件、**1.6 秒**、2200×1715，板框 / 焊盘 / 双色走线（红顶层、蓝底层）/
丝印位号 / 过孔全部完整，背景为 PCB 文档自身的黑底（EDA 里的标准呈现）。

产物：`evidence/pcb/breath555v3-pcb.png`。

**注意区分**：这里的"渲染"是把 PCB **画成平面图**，不是导出 3D 模型。上表"3D 渲染导出 ❌"
指的是 STEP/OBJ 那类可再导入的三维文件，仍然是不可用的。

---

## 六、边界（不藏）

- **两个工程有真实 PCB 了**（`BREATH555v3` 布过线；`REFITCaseE` 接口换代后刚导入）。
  `REFITCaseE` 已随仓库入库（`fixtures/REFITCaseE/`，466 KB），**评委 clone 下来就能跑**，
  不需要本地 projects 目录。
- ~~**焊盘号与引脚号视为同一个编号。** 若某些封装焊盘号与符号引脚号不同（如 Type-C 的焊盘 1–16
  对符号 A1/A4/B1/B4），T3 会误报。当前样本没触发。~~
  **已触发，且通过（Case E 实测）**：`REFITCaseE` 的 J1 就是 Type-C，
  符号引脚与封装焊盘**两边同为** `A1B12 / A4B9 / A5 / A6 / A7 / A8 / B1A12 / B4A9 / B5 / B6 / B7 / B8`
  + 4 个固定脚（`1`–`4`），共 16 脚，T3 报 24 脚 == 24 焊盘、网络不符 0。
  原因是这个工程的符号与封装**同源**。若换成"符号用 A1/B12、封装用 1–16"的异源组合，**仍会误报** ——
  这条风险没消除，只是有了第一个正面样本。
- **T2 的 BOM 归属用的是原理图的 `Add into BOM` 标记**，不是真实导出的 BOM 文件。
  给了 `--bom` 就改用文件（对应 `evidence/case-a/bom/*.csv`）。
- **A3 的「板框开孔」仍未验证。** 导入 PCB 只会生成器件，**不会自动生成板框**——
  `REFITCaseE` 的 PCB 渲染图里能看到 6 个器件和飞线，但**没有板框轮廓**。
  开孔尺寸（Type-C 约 8.94×7.3 mm，Micro-USB 约 7.7×5.6 mm）要在 PCB 编辑器里手工画。**这是 A3 唯一的堵点，不是逻辑没想通。**
- **写入路径未验证。** 能读不等于能写；`.epcb2` 的写回、客户端重载、DRC 复跑这条链没做过。

---

## 七、复现

```bash
python -m src.ingest.epcb <工程.eprj3>          # 只看 PCB 解析结果
python -m src.verify.triple <工程.eprj3>        # A6 四项判定
python -m src.demo                              # 含 v3(PASS) 与 caseA(FAIL) 对照
```
