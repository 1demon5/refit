# 真模型实测记录

每条记录 = 一次真实 API 调用。**密钥不入库**，只用环境变量传，跑完即弃。

复跑方式：接 OpenAI 兼容端点只改三个环境变量。

```bash
REFIT_LLM_BASE=<厂商 endpoint> \
REFIT_LLM_KEY=sk-... \
REFIT_LLM_MODEL=<模型名> \
REFIT_LLM_VENDOR=<厂商名> \
python -m src.compat.matrix --real --json-out evidence/compat/real-<厂商>.json
```

---

## 汇总

| 厂商 | 模型 | 日期 | 结果 | 违规 | 耗时 | tokens |
|---|---|---|---|---|---|---|
| DeepSeek | `deepseek-chat` | 2026-12-06 | FAIL | G4×2 | 1.27 s | 1,471 |
| 阿里云通义 | `qwen-flash` | 2026-12-06 | FAIL | G4×1 | 2.83 s | 1,731 |
| 智谱 | `glm-4-flash` | 2026-12-06 | **未跑通** | 401 身份验证失败 | — | — |

**2/3 家跑通。** 第 3 家卡在 key 无效，不是代码问题。

---

## 2026-12-06 · DeepSeek `deepseek-chat`

| 项 | 值 |
|---|---|
| endpoint | `https://api.deepseek.com/v1` |
| 任务 | Case C：`U1 CH32V203C8T6 → GD32E230C8T6`，7 条网络 |
| 结果 | 7 条网络全给出，**2 条 G4 违规** |

```
[G4] V33  脚36(PF7) 不是 VDD 脚（电源接到非电源脚）
[G4] GND  脚35(PF6) 不是 VSS 脚（电源接到非电源脚）
```

错误模式与 `mock-hardcode`（"按源脚号硬搬"的构造错误解）**逐字相同**。

---

## 2026-12-06 · 阿里云通义 `qwen-flash`

| 项 | 值 |
|---|---|
| endpoint | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 任务 | 同上 |
| 结果 | 7 条网络全给出，**1 条 G4 违规** |

```
[G4] V33  脚36(PF7) 不是 VDD 脚（电源接到非电源脚）
```

---

## 两家对比：同一个坑，两种深度

| | V33 | GND | 违规数 |
|---|---|---|---|
| DeepSeek | 接到脚 36 (PF7) ✘ | 接到脚 35 (PF6) ✘ | 2 |
| 千问 | 接到脚 36 (PF7) ✘ | **接对了** ✔ | 1 |

两家**都栽在 V33 上**，都把它搬到同位号的脚 36 —— 而脚 36 在 GD32E230 上是 PF7，不是电源脚。
这是"按脚号硬搬"的典型表现，说明这个错误模式在真实模型里**高度普遍**，不是人为构造的。

区别在于 GND：千问查了目标器件的 VSS 在哪，DeepSeek 没有。

**这对评分器是个好测试**：它能把"全错"和"半对"区分开（2 条 vs 1 条），
而不是只给一个笼统的 PASS/FAIL。

---

## 智谱 GLM：为什么没跑通

```
{"error":{"code":"1000","message":"身份验证失败。"}}
```

用 `curl` 直接打 `https://open.bigmodel.cn/api/paas/v4/chat/completions` 也是同样的返回，
说明**不是适配器的问题，是 key 本身不被接受**。

智谱的 API Key 形如 `<id>.<secret>`（两段用点连接），长度通常 60+ 字符。
如果从控制台复制时漏了后半段、或者复制的是"应用密钥"而非"API Key"，都会出现这个错误。

**这一条不改判**：A9 的判据是"≥3 家跑通"，跑不通就是没跑通，不能因为代码没问题就算数。
