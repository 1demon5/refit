# A9 多模型兼容矩阵 · 接入说明

> 矩阵衡量的不是模型的口才，是**它给的重映射计划在电气上成不成立**。

---

## 一、任务是什么

同一份任务发给所有模型，内容固定，不改一个字：

> 把一块已画好的原理图上的主控从 `CH32V203C8T6` 换成 `GD32E230C8T6`，
> 其余器件与网络名都不能动。给出**引脚重映射计划**。

输入给模型的三样东西：

1. 源主控的完整引脚表（`48 脚 脚名`）
2. **它现在连接的网络**与每个网络接在哪些脚上（7 条）
3. 目标主控的完整引脚表（48 脚）

要求五条：电源网连全部同角色脚、信号网按主信号匹配、脚号不得重复、只能用真实脚号、不许漏网。

输出：严格 JSON

```json
{
  "plan": {
    "V33": [{"number": "1", "name": "VDD"}, ...],
    "N_RST": [{"number": "7", "name": "NRST"}],
    ...
  },
  "reasoning": "一句话说明分配策略"
}
```

看完整 prompt：

```bash
python -m src.compat.grade --graph evidence/health/graph_caseb_before.json \
  --source-model CH32V203C8T6 --target-model GD32E230C8T6 \
  --mcu-json evidence/case-b/mcus.json --plan evidence/case-c/plan.json --show-task
```

---

## 二、怎么判对错（四条，与模型无关）

| 规则 | 名称 | 判什么 | 违背说明什么 |
|---|---|---|---|
| **G1** | 覆盖 | 源器件每个已连接网络都必须出现在计划里 | 漏做 / 越权（多给了不存在的网络） |
| **G2** | 存在 | 每个脚号必须是目标器件真实存在的脚 | 幻觉——模型编了个脚 |
| **G3** | 互斥 | 同一脚号不得分给两个不同网络 | 短路 |
| **G4** | 功能 | 电源网 → 目标脚必须是同角色电源脚；信号网 → 目标脚主信号必须是源网络出现过的主信号 | 错位——电源接到 GPIO 上，或信号挪到了别的功能脚 |

**四类错误性质完全不同，所以分开报，最后不给"综合得分"。** 一个 90 分和 60 分的差别，
远不如"它在 G4 上犯了两次"来得有用。

判据里**没有**任何"标准答案"。G4 用的是器件自身引脚表里的主信号，不是我们算出来的计划。

---

## 三、内置的四个模拟器（不需要任何 key）

```bash
python -m src.compat.matrix
```

```
任务：U1 CH32V203C8T6 → GD32E230C8T6　网络 7 条　目标脚 48 个
适配器                   厂商          结果
------------------------------------------------------------------------
  [PASS] mock-reference        （模拟）    网络 7/7　违规 0
  [FAIL] mock-hardcode         （模拟）    网络 7/7　违规 2 {'G4': 2}
         [G4] V33        脚36(PF7) 不是 VDD 脚（电源接到非电源脚）
         [G4] GND        脚35(PF6) 不是 VSS 脚（电源接到非电源脚）
  [FAIL] mock-hallucinate      （模拟）    网络 7/7　违规 1 {'G2': 1}
         [G2] V33        目标器件没有脚 99（幻觉）
  [FAIL] mock-incomplete       （模拟）    网络 6/7　违规 1 {'G1': 1}
         [G1] V33        网络未出现在计划里（漏做）
------------------------------------------------------------------------
通过 1/4
```

四个模拟器分别在证明一件事：

| 适配器 | 证明什么 |
|---|---|
| `mock-reference` | 评分器**不误杀**正确答案 |
| `mock-hardcode` | 评分器能抓住**"按脚号硬搬"**——这正是 Case C 里没有工具时会犯的错（V33 接到 PF7、GND 接到 PF6） |
| `mock-hallucinate` | 能抓住幻觉脚号 |
| `mock-incomplete` | 能抓住漏做 |

**这四个不通过 1 个，矩阵就没有意义。** 所以它们被写进 `python -m src.demo`，一起跑。

---

## 四、接真模型（30 秒）

任何**OpenAI 兼容**的 chat 接口都能接。国内五家都提供该协议：

| 厂商 | base_url 示例 | 模型名示例 |
|---|---|---|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` |
| 豆包 | `https://ark.cn-beijing.volces.com/api/v3` | `doubao-pro-32k` |

```bash
set REFIT_LLM_BASE=https://api.deepseek.com/v1
set REFIT_LLM_KEY=sk-xxxxxxxx
set REFIT_LLM_MODEL=deepseek-chat
set REFIT_LLM_VENDOR=DeepSeek        # 可选，只用于 CSV 记录

python -m src.compat.matrix --real --csv compat/matrix.csv
```

`--real` 会在四个模拟器之后追加一个真模型适配器，一起判、一起记。

**每换一家，只改这三个环境变量，代码一行不动。** 这是矩阵"兼容性"的实际含义——
不是我们适配了多少家，是接一家需要多少工作量。

---

## 五、CSV 怎么读

`compat/matrix.csv` 的列：

| 列 | 含义 |
|---|---|
| `model` / `vendor` / `version` | 模型标识，真模型时 `version` 记的是模型名 |
| `case` | 跑的是哪个案例（当前固定 `case-c`，异引脚场景最有区分度） |
| `nets_planned` / `nets_expected` | 覆盖了几个网络 / 应覆盖几个 |
| `pass` | 是否零违规 |
| `violations` / `by_rule` | 违规数 / 按规则分布（`G4:2` 表示功能错 2 处） |
| `seconds` / `tokens` | 耗时 / token 用量（真模型才有） |
| `note` | 适配器说明 |

**成功率 = `pass` 为 True 的行数 / 该模型跑的次数。** 同一模型跑 3 次取成功率，
而不是取单次结果——模型的随机性本身就是被衡量的对象。

---

## 六、当前状态（诚实标注）

| 项 | 状态 |
|---|---|
| 任务定义与 prompt | ✅ 完成 |
| 评分器 G1–G4 | ✅ 完成，四个模拟器区分正确 |
| 真实模型适配器 | ✅ 代码完成（OpenAI 兼容协议），**未实测** |
| 真实厂商实测 | ❌ **未做**——本机没有可用的模型 API 通道 |

所以 `ACCEPTANCE.md` 里 A9 标 **🟨**，不是 ✅。

已完成的只是"框架自证"：评分器能区分对错、接入只差三个环境变量。
**"≥3 家厂商在同一测试集跑通"这句话目前没有实测支撑，不能写进验收表。**

---

## 七、边界

- **只用一个案例（case-c）。** 它是唯一有"电源脚在目标上变成 GPIO"的场景，区分度最高，
  但也意味着矩阵没覆盖同封装换芯（那种场景下按脚号硬搬也能过，区分不出模型好坏）。
- **temperature 固定 0。** 衡量的是模型在该任务上的能力下限，不是它的多样性。
- **只看最终 JSON。** 推理过程的正确性不判——那既不可靠也不可复现。
- **G4 依赖引脚名里的主信号。** 若某型号引脚名是纯数字（无功能名），G4 会退化成"必须有引脚"，
  这条规则就失效了。当前两个型号的引脚名足够。
