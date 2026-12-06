# 真模型实测记录

每条记录 = 一次真实 API 调用。**密钥不入库**，只用环境变量传。

复跑方式：

```bash
REFIT_LLM_BASE=https://api.deepseek.com/v1 \
REFIT_LLM_KEY=sk-... \
REFIT_LLM_MODEL=deepseek-chat \
REFIT_LLM_VENDOR=DeepSeek \
python -m src.compat.matrix --real --json-out evidence/compat/real-deepseek.json
```

---

## 2026-12-06 · DeepSeek `deepseek-chat`

| 项 | 值 |
|---|---|
| 厂商 / 模型 | DeepSeek / `deepseek-chat`（OpenAI 兼容协议） |
| endpoint | `https://api.deepseek.com/v1` |
| 耗时 | 1.27 秒 |
| token | 1,471 |
| 任务 | Case C：`U1 CH32V203C8T6 → GD32E230C8T6`，7 条网络，目标 48 脚 |
| 结果 | **FAIL**，7 条网络全部给出，但 2 条 G4 违规 |

违规明细：

```
[G4] V33  脚36(PF7) 不是 VDD 脚（电源接到非电源脚）
[G4] GND  脚35(PF6) 不是 VSS 脚（电源接到非电源脚）
```

### 这条记录为什么有价值

它的错误模式和 `mock-hardcode`（"按源脚号硬搬"的构造错误解）**逐字相同** ——
两颗电源网络都被搬到目标器件同位号引脚上，没有去看目标器件该脚的真实功能。

也就是说：

1. **适配器真的能接真 API**，不是只跑模拟；
2. **评分器真的能识破真模型的错**，而不是见谁都放行；
3. 模型会犯的错，恰恰是我们预判的那一类——**按脚号硬搬**。

第 3 点最有意思：这说明 G4（功能违规）这条规则不是拍脑袋加的，它命中的是真实模型的实际行为。

### 但 A9 还没过

判据是「**≥3 家厂商**在同一测试集跑通」。现在只有 1 家。
框架支持 4 种协议（`compat/PROTOCOL.md`），接一家只改三个环境变量，**但没跑过就不算数**。

---

## 汇总

| 厂商 | 模型 | 日期 | 结果 | 违规 |
|---|---|---|---|---|
| DeepSeek | deepseek-chat | 2026-12-06 | FAIL | G4×2 |
