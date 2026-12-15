# 模型卡 · 这个项目里模型干什么、不干什么

> 一句话：**判定不靠模型。** 模型只出候选与解释，正确性由程序对拍和 DRC 实跑裁决。
> 这一页写清楚当前版本模型出现的每一处、怎么接、以及它被证伪的证据。

---

## 一、模型现在出现在哪

| 位置 | 用途 | 参与判定？ |
|---|---|---|
| `src/compat/matrix.py`（A9 矩阵） | 把同一道重映射题发给多家厂商，用同一评分器 G1–G4 打分 | ❌ 只被评测，不参与本工具的判定 |
| `src/compat/grade.py` | 评分器本身：规则实现，不含模型 | — 规则 |
| `src/agent/llm.py` | 意图解析（把口语翻成 `action / 位号 / 值`） | ❌ 只补意图，**不参与判定**；默认关闭，见第五节 |

主路径（`python -m src.agent "删除 C5"`）**一次模型都不调用**：
意图解析是 `src/agent/intent.py` 里 30 条正则，判定是 `src/decide/` 下的规则。
`src/agent/llm.py` 只有在你显式设了 `REFIT_LLM_INTENT=1` 且配了 key 时才会被问到，
而且**只在正则认不出动作时**问一次。
这意味着**没有 API key 也能跑完全部 48 个已判判项与 399 条单测**。

---

## 二、怎么接一个模型（只用于 A9）

OpenAI 兼容端点，三个环境变量，密钥只走环境不进仓库：

```bash
REFIT_LLM_BASE=<厂商 endpoint> \
REFIT_LLM_KEY=<密钥> \
REFIT_LLM_MODEL=<模型名> \
REFIT_LLM_VENDOR=<厂商名> \
python -m src.compat.matrix --real --json-out evidence/compat/real-<厂商>.json
```

不给 `--real` 时跑的是 mock（`mock-gold` / `mock-hardcode` / 两类负例），
用来证明**评分器本身**能区分正解与三类错解 —— 这一步不需要网络。

### 发给模型的是什么

只有三样，**不发工程文件、不发 PCB、不发库**：

1. 源主控的完整引脚表（脚号 + 脚名，48 脚）
2. 7 条网络各自接在哪些脚上
3. 目标主控的完整引脚表（48 脚）

### 要模型回什么

严格 JSON，`{"plan": {"网络名": [{"number","name"}, ...]}, "reasoning": "..."}`。
解析失败按「格式不合」判 FAIL，不猜、不修补 —— 修补会把模型的错变成我们的错。

看完整任务原文：

```bash
python -m src.compat.grade --graph evidence/health/graph_caseb_before.json \
  --source-model CH32V203C8T6 --target-model GD32E230C8T6 \
  --mcu-json evidence/case-b/mcus.json --plan evidence/case-c/plan.json --show-task
```

---

## 三、实测结果：3 家全部接入成功，**0 家任务通过**

| 厂商 | 模型 | 耗时 | tokens | 任务判定 | 违规 |
|---|---|---|---|---|---|
| DeepSeek | `deepseek-chat` | 1.27 s | 1,471 | FAIL | G4×2 |
| 阿里云通义 | `qwen-flash` | 2.83 s | 1,731 | FAIL | G4×1 |
| 智谱 | `glm-4-flash` | 12.85 s | 1,565 | FAIL | G4×2 |

同一任务、同一评分器、同一 Case C。三家**都把 `V33` 搬到了脚 36**，而脚 36 在 GD32E230 上是 `PF7`，不是电源脚。

这条数据是这张模型卡的核心：**它记录的不是「我们接了模型」，而是「我们证明了这个任务上模型会错，而且错法可复现」**。
细节与原始 JSON 见 [`compat/runs.md`](../compat/runs.md) 与 `evidence/compat/real-*.json`。

---

## 四、为什么不让模型裁决

1. **错法一致**：三家独立厂商在同一处犯同一个错（按源器件脚号硬搬）。这不是某家的偶然，是任务的固有陷阱。
2. **错的代价不对称**：把 `V33` 接错脚，人眼看不出来，上电才炸。判定必须可复算。
3. **可复算才有得争**：规则判 FAIL 时能指出「脚 36 = PF7 ≠ 电源脚」，模型说「我觉得可以」没法对账。

所以分工是固定的：**模型出候选，规则出结论**。项目的 48 判项、260 条单测里没有一条依赖模型输出。

---

## 五、hybrid 路线：模型只补意图（已实现，默认关闭）

目标：让「一句话」多听懂一些说法，但**不让模型碰电气事实**。

开启方式（不设就是纯正则，一次都不联网）：

```bash
REFIT_LLM_INTENT=1 \
REFIT_LLM_BASE=<OpenAI 兼容 endpoint> \
REFIT_LLM_KEY=<密钥> \
REFIT_LLM_MODEL=<模型名> \
python -m src.agent "右边那颗小电容别要了" -p <工程> --no-write
```

### 三道闸

| 闸 | 规矩 | 守它的测试 |
|---|---|---|
| 只在空白处上手 | 正则 `action != "unknown"` 时**根本不问模型**，一个字都不改 | `test_regex_result_is_never_touched_when_it_already_understood` |
| 输出必须过 schema | 手写校验（type / required / enum / pattern / items / additionalProperties）；**多写一个 `verdict` 字段都算不合格** | `test_an_extra_field_is_rejected` |
| 位号必须在工程里 | 模型给的位号有一个不在工程里 → **整句不采信**，回 `NEED_INFO`，不猜 | `test_a_designator_the_project_does_not_have_is_not_believed` |

任何异常（超时、回包不是 JSON、验不过）→ 返回 `None`，调用方原样保留正则结果。
判定字段（`verdict` / `violations` / `blocked`）**不在这条链路上**，schema 里也没有这些字段。

### 没做到的

- **把结论翻成人话**：还没接。现在的「人话」是模板（`pipeline.VERDICT_TEXT` + 逐条理由），
  好处是同一结论永远同一句话，不会今天这么说、明天那么说。
- **多轮指代的模型兜底**：仍只认上一句（见 `docs/COVERAGE.md` 红档「多阶指代」）。

---

## 六、密钥与数据

- 密钥只从环境变量读，**不入库、不写日志**；`--real` 才发请求
- 发出去的是引脚表与网络名，**不含工程文件、封装、PCB 走线**
- 实测产物（`evidence/compat/real-*.json`）只存分数与模型原文，不含密钥
- 换端点只改 `REFIT_LLM_BASE`，代码里没有厂商分支

---

## 七、这张卡的维护约定

模型相关的能力，**只有实测过的才写进来**：

- 写「接入成功」必须附厂商、模型名、耗时、tokens
- 写「任务通过」必须附评分器输出与违规条目
- 未实现的能力写在第五节，并显式标「未实现」
