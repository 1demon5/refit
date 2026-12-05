# 约束账本（A5）

> 网表 diff 只能回答“变没变”，回答不了“变的那处能不能变”。
> 约束账本把**不可动的东西**显式落盘，改版后逐条对，违反数必须为 0。

---

## 一、五类约束与判定规则

| 类别 | 锁的是什么 | 判定规则 | 为什么锁 |
|---|---|---|---|
| `diff_pair` | 差分对 | 两网都在，且每网 ≥2 个成员 | 拆一根等于信号链路废掉，且这种改动在图上很不显眼 |
| `debug_if` | 调试口（SWDIO/SWCLK/JTAG） | 两网都在，且仍连到「主控级器件」（≥16 脚） | 丢了调试口，板子回来没法烧录/返修 |
| `crystal` | 晶振网络 | 每网 ≥2 个成员（晶体脚 + 负载电容） | 少一颗负载电容，起振裕量直接不够 |
| `rail` | 电源域 | 每个电源/地网仍在，且仍至少接一个**电源脚** | 电源脚被挪到 GPIO 上是会烧板的 |
| `locked` | 用户指定的关键网络 | 除被换器件外，成员逐一不变 | 像 NRST/BOOT0 这类，动了就是改了功能 |

判定故意**不看脚号**，只看“还在不在、还够不够”。因为换芯必然改脚号，锁脚号等于锁死改版。

---

## 二、生成与校验

```bash
# 从改版前的图提取账本
python -m src.constraints.ledger build --graph <before.graph.json> --out ledger.json

# 改版后逐条校验
python -m src.constraints.ledger check --ledger ledger.json --graph <after.graph.json> --target U1
```

账本条目示例（`evidence/constraints/cased.json`，Case D 的板，10 条）：

```
K01 debug_if   N_SWCLK,N_SWDIO     调试口，改版不能丢
K02 crystal    XTAL_IN,XTAL_OUT    晶振网络，每网至少 2 个成员
K03 rail       V33                 电源域 3.3V，必须仍接电源脚
K04 rail       GND                 地网络
K05..K10 locked N_BOOT / N_RST / N_SWCLK / N_SWDIO / XTAL_IN / XTAL_OUT
```

---

## 三、四个案例的校验结果

| 案例 | 账本条目 | 违反 | 说明 |
|---|---|---|---|
| Case A（TP4056 → TP4056(KTP)） | 3（rail×3） | **0** | 换的是充电 IC，电源域未动 |
| Case B（CH32V203 → GD32F303） | 7（debug_if×1 + rail×2 + locked×4） | **0** | 同脚号换芯 |
| Case C（CH32V203 → GD32E230） | 7 | **0** | **V33 由 5 脚变 4 脚、GND 由 4 变 3，但电源域仍在且仍接电源脚** |
| Case D（负载电容 15pF → 5.6pF） | 10 | **0** | 晶振两网成员数不变，调试口仍在 |

Case C 是最能说明规则设计合理的一条：电源脚重分配**必然**改变成员，但账本只看“电源域还在不在、还接不接电源脚”，所以判 PASS 而不是误报。

---

## 四、三个 bug（都是“判据写错”，不是接口问题）

### 1. `VCC` / `GND` 不被当成电源脚

第一版跑 Case A 直接 FAIL：

```
BAD K02 rail VBUS
BAD K03 rail GND
```

原因是 `canon()` 只认 `VDD/VSS/VDDA/VSSA/VBAT`，而 555 板上的脚叫 `VCC`、`GND`。

修复分两步，第二步很关键：先把 `VCC/GND/AGND/...` 收进电源角色，再**归一**成电气等价角色——
`VCC→VDD`、`GND/AGND/DGND/PGND/VEE→VSS`。不归一的话，“GND”和“VSS”会被判成两种角色，
在两个厂家之间比对时制造假冲突。

### 2. `debug_if` 假设“主控就是被换器件”

Case D 换的是负载电容，主控没动，但规则写成“必须连到 `--target`”，于是报“未连接到主控 C6”。

改成按**脚数**判：网络上有没有 ≥16 脚的器件。不依赖位号命名习惯，也不假设换的一定是主控。

### 3. 把「已经建好的图」又当网表建了一遍

ECO 里我把 `graph_*.json`（自己的产物）传给 `build_graph()`，结果网络全空，7 条约束全报“已消失”。

修复：先看结构——有 `nets/components/pins` 就当作图，否则才建图。

> 这三个都不是接口撒谎，是**判据本身写错**。约束校验特别容易出这类错，因为它判的是“语义有没有被破坏”，
> 而语义的定义权在我们手里，定义错一次，结果就全反。

---

## 五、边界（没做的，说清）

| 项 | 说明 |
|---|---|
| `diff_pair` 没被真实触发 | 四个夹具板上都没有差分对（无 USB/CAN 网络），规则写好了但没跑过真实数据 |
| PCB 级约束未实现 | 板框、叠层、锁定区域、器件禁布区属于 PCB 侧；CLI 读 PCB 图元在本版本会报内部错误，做不了 |
| 锁定网络靠默认规则挑 | 目前默认挑「调试口 + 晶振 + NRST/BOOT0」，真正的“用户点名锁定”还没有交互入口 |
| 账本与电压域账本分离 | `constraints.json` 里现在是 `rails` 一张表 + `constraints` 一张表，还没合并成单一账本文件 |

---

## 六、代码与证据

| 文件 | 职责 |
|---|---|
| `src/constraints/ledger.py` | 提取账本（build）+ 逐条校验（check） |
| `evidence/constraints/*.json` | 各板的账本与校验结果 |
| `src/report/eco.py` | 把约束保全作为 ECO 的第五个维度 |
