# ECO 变更单｜Case A｜同封装换芯：TP4056 → TP4056(KTP)

- 目标器件：`U3`
- 判定：**PASS**（4 项可判，全部通过）

| 维度 | 该回答的问题 | 结果 |
|---|---|---|
| 拓扑 | 连线有没有被意外改动 | PASS　器件 37→37，网络 25→25，计划外差异 0 处 |
| 物料 | 料有没有真的换 | PASS　行 16→16，位号 37→37，变化字段 4 个（均在 U3） |
| 语法 | EDA 自己的检查过不过 | PASS　错误 0→0，条目 2→2 |
| 语义 | 电气裕量有没有被破坏 | PASS　隐患 1→1，新增 0 |

## 一、拓扑变更
差异网络：**0 个**（25 个网络逐引脚一致）

## 二、物料变更

| 位号 | 字段 | 换前 | 换后 |
|---|---|---|---|
| U3 | Comment | TP4056 | TP4056(KTP) |
| U3 | Manufacturer Part | TP4056 | TP4056(KTP) |
| U3 | Manufacturer | （空） | KTP(科泰普) |
| U3 | Supplier Part | C9900002169 | C54176825 |

## 三、DRC

错误数：0 → **0**　条目数：2 → 2

规则构成（换前）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN
规则构成（换后）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN

## 四、体检

隐患总数：1 → 1　error：0 → 0

---

> 生成方式：`python -m src.report.eco --case case-a`。四类证据均从原始文件重算，不读缓存结论。
