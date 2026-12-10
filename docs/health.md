# 电气裕量体检（L1.5）

> 语法级 ERC/DRC 查不出的一类隐患：器件选型或连接在**电气上越界**，但拓扑合法。
> 例：5V 轨上放 4V 耐压电容、3.3V 专供型号接 3.7V 电池、去耦电容被删掉、上拉接到超出输入耐压的轨。
>
> 体检层只读不改：不改工程，不产生副作用，可反复跑、可前后对比。

---

## 一、能判什么、不能判什么（先说边界）

| 规则 | 内容 | 可判性 | 依据 |
|---|---|---|---|
| `CAP_VOLTAGE_DERATING` | 电容耐压不足（含 20% 降额） | ✅ 可判 | 库里有 `Voltage Rating` |
| `SUPPLY_OUT_OF_RANGE` | 器件电源输入脚超出 `Voltage - Supply` | ✅ 可判 | 库里有该字段 |
| `MISSING_DECOUPLING` | 电源脚上没有 ≥100nF 且另一端接地的电容 | ✅ 可判 | 纯结构 |
| `PULLUP_DOMAIN_MISMATCH` | 上拉电压超出被上拉器件的输入耐压 | ✅ 可判 | 结构 + `Voltage - Supply` |
| `INPUT_PROTECTION` | 输入轨上没有保险丝/PTC | ⚠️ 启发式 | 按位号 `F*` 或名称含 Fuse/PTC 判断，只能给 warn |
| `MOS_SOA` | MOS 安全工作区 | ❌ **不可判** | 实测 BC847C 在库中只有型号名，无 Vds/Vce/Id |
| `DC_BIAS_DERATING` | 电容 DC-Bias 曲线 | ❌ **不可判** | 库中无曲线数据；已用耐压 × 0.8 近似覆盖在 R1 里 |

**这两条"不可判"是显式声明在输出里的**，不静默跳过、不假装能判。

---

## 二、输入

| 输入 | 来源 |
|---|---|
| `design.graph.json` | `src/ingest/build_graph.py` 从真实网表生成 |
| 电压域账本 | 由网络名推断（`RAIL_PATTERNS`），可人工覆盖；`--write-constraints` 落盘 |

账本里 `confirmed: false` 是刻意保留的——**推断不等于确认**。人工核对后改 `rails` 并置 `true`。

---

## 三、用法

```bash
# 单板体检
python -m src.health.inspect --graph evidence/health/graph_clean.json

# 落盘报告 + 电压域账本
python -m src.health.inspect --graph evidence/health/graph_clean.json \
        --json-out evidence/health/report.json \
        --write-constraints evidence/health/constraints.json

# 缺陷注入集评测（检出率 / 误报）
python -m src.health.bench

# 改版前后复检对比（A11）
python -m src.health.delta --before rep_before.json --after rep_after.json --label "Case A"
```

---

## 四、评测结果（A10）

12 个注入缺陷，**检出 12 个，检出率 100%**；3 块正常板 **0 个 error 级误报**。

| ID | 期望规则 | 器件 | 结果 |
|---|---|---|---|
| D01 | CAP_VOLTAGE_DERATING | C3 | ✅ VBUS 5V 上用 4V 耐压 |
| D02 | CAP_VOLTAGE_DERATING | C3 | ✅ 5V 耐压、无降额 |
| D03 | CAP_VOLTAGE_DERATING | C4 | ✅ VBAT 上用 2.5V 耐压 |
| D04 | CAP_VOLTAGE_DERATING | C4 | ✅ 4V 耐压、降额不足 |
| D05 | SUPPLY_OUT_OF_RANGE | U2 | ✅ 3.3V 型号代 3.7V 电 |
| D06 | SUPPLY_OUT_OF_RANGE | U2 | ✅ 5V 型号欠压 |
| D07 | SUPPLY_OUT_OF_RANGE | U2 | ✅ 低压型号过压 |
| D08 | MISSING_DECOUPLING | U2 | ✅ 删掉 555 去耦 |
| D09 | MISSING_DECOUPLING | U3 | ✅ 删掉充电 IC 去耦 |
| D10 | MISSING_DECOUPLING | U2 | ✅ 去耦降到 47nF |
| D11 | PULLUP_DOMAIN_MISMATCH | R1 | ✅ 上拉到 5V 超 555 上限 |
| D12 | PULLUP_DOMAIN_MISMATCH | R2 | ✅ 同上 |

正常板：

| 板 | error | warn |
|---|---|---|
| 555 呼吸灯板（37 器件） | 0 | 1（`INPUT_PROTECTION`：VBUS 无保险丝） |
| Case A 换芯后（37 器件） | 0 | 1（同上） |
| Case B 换主控后（11 器件） | 0 | 0 |
| 官方四层样本（294 器件，2026-12-10 加） | 0 | 4（`PULLUP_DOMAIN_MISMATCH`：5V 上拉 3.3V 器件） |

> **那句 warn 是真缺陷，不是误报**——那两块板确实没做输入保护。所以误报数按 "error 级且非已知真实缺失" 计，为 0。

官方四层样本这一行是 2026-12-09 核验报告捅出来的：原来 5 条 error，拆开看是三类问题，
2026-12-10 全修：

| 原问题 | 原因 | 修法 |
|---|---|---|
| U4 接 5V 被判「低于下限 6V」 | 料库单值 `6V` 是**最高供电电压**，被 `parse_range` 当成区间 (6,6) | 新增 `parse_supply`：单值只判上限，下限留空 |
| R3–R6 的 5V 上拉判 error | 用芯片的**供电上限**当 IO 输入耐压；I2C 5V 上拉是常见设计 | 降为 warn，写明「引脚是否 5V 耐受要查手册」 |
| 界面上只有「error 5」 | `_audit` 只存 summary，findings 被丢 | ctx 落 `findings`，界面逐条列（规则/器件/网络/依据） |

这三条现在由 `tests.test_agent.TestHealthFalsePositives` 的 5 条测试钉住。

### ⚠️ 这个 100% 必须这样理解

缺陷集是**按已实现规则的判定模式构造**的，所以它衡量的是「规则是否按设计触发」，
**不是「规则覆盖了真实世界的全部缺陷」**。后者需要第三方缺陷语料。

真正有说服力的是下面两件事——它们是**先跑正常板、再改规则**打出来的：

---

## 五、两个真 bug（评测的价值所在）

### bug 1：把电池端子当成了电源输入 → 误报

第一版在 Case A 的正常板上报了 1 个 error：

```
U3.5 接 VBAT(3.7V)，器件供电范围 4.5~6.5V，低于下限
```

U3 是 TP4056，它的 `Voltage - Supply` 4.5~6.5V 指的是 **VCC 输入**（USB 5V），
而 5 脚 `BAT` 是**接电芯的**，本来就该是 3.0~4.2V。

**误报。** 修正：R2 只对「电源输入脚」生效，显式排除 `BAT`。修正后三块正常板 error 全为 0。

### bug 2：同一器件多脚同网 → 规则静默跳过

修完 bug 1 后，D05–D07（供电越界）依然全部漏检，而规则本身没报错。

根因：`nets_of()` 用「网络 → 第一个引脚」建映射。U2 的 `VBAT` 上同时挂着 `RESET(4)` 和 `VDD(8)`，
先遇到 4 脚，于是 `VBAT → U2.4(RESET)`，R2 一看"不是电源脚"就跳过了整条判断。

**漏检却不报错，是最难发现的一类缺陷。** 修正：改为**按引脚遍历**（`pins_on_nets`），
同一网络的多个电源脚各自判。

> 这两条都写进了代码注释。第 2 条尤其值得记：**"用集合/字典去重"在电气语义上经常是错的，
> 因为同一个网络上的不同引脚扮演不同角色。**

---

## 六、A11：改版不引入新隐患

改版前后各体检一次，按 `(规则, 器件, 网络)` 三元组比对：

| 改版 | 条目 | 新增隐患 | 判定 |
|---|---|---|---|
| Case A（TP4056 → TP4056(KTP)） | 1 → 1 | **0** | PASS |
| Case B（CH32V203 → GD32F303） | 0 → 0 | **0** | PASS |

---

## 七、代码与证据

| 文件 | 职责 |
|---|---|
| `src/health/inspect.py` | 规则引擎 + CLI（电压解析、账本推断、5 条规则） |
| `src/health/bench.py` | 12 缺陷检出率 + 正常板误报 |
| `src/health/delta.py` | 改版前后隐患差异（A11） |
| `tools/make_defect_set.py` | 缺陷注入生成器（含每个缺陷的期望规则） |
| `evidence/health/defects/` | 12 个变体网表 + manifest |
| `evidence/health/bench.json` | 评测明细 |
| `evidence/health/rep_*.json` | 各板体检报告 |
| `evidence/health/constraints_*.json` | 电压域账本 |

---

## 八、下一步

| 项 | 说明 |
|---|---|
| 电压域人工确认 | 现在全是推断（`confirmed: false`），需要人工过一遍落盘 |
| 缺陷集扩到第三方语料 | 现在的 12 个自造，说服力有限 |
| R5/R6 补数据 | 需要库里补 Vds/Id 与 DC-Bias 曲线，源头上没有就只能声明不可判 |
