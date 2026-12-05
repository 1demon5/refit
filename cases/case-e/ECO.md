# ECO 变更单｜Case E｜接口换代：Micro-USB → Type-C（新增 2 颗 CC 下拉）

- 目标器件：`J1`
- 判定：**PASS**（5 项可判，全部通过）

| 维度 | 该回答的问题 | 结果 |
|---|---|---|
| 拓扑 | 连线有没有被意外改动 | PASS　网络 5→7，声明连接点 18，未声明变化 0 处 |
| 物料 | 料有没有真的换 | PASS　行 4→5，位号 4→6，变化字段 3 个（均在 J1） |
| 语法 | EDA 自己的检查过不过 | PASS　错误 0→0，条目 4→2 |
| 约束 | 不可动的东西有没有被碰 | PASS　账本 2 条（rail），违反 0 |
| 语义 | 电气裕量有没有被破坏 | PASS　隐患 1→1，新增 0 |

## 一、拓扑变更
替换器件：J1　新增器件：R4, R5
新增网络：N_CC1, N_CC2　声明连接点：18 个

未声明变化：**0**（新增的每个引脚、每条网络都由换代计划解释）

## 二、物料变更

| 位号 | 字段 | 换前 | 换后 |
|---|---|---|---|
| J1 | Comment | MICRO5P | Type-C-16P |
| J1 | Manufacturer Part | MICRO5P | Type-C-16P |
| J1 | Supplier Part | C9900018929 | C9900216560 |

封装变化（单独判定：接口换代，允许）：
  - J1　MICRO-USB-SMD_MICRO-21-P2-T3 → USB-C-SMD_GT-USB-7010E

## 三、DRC

错误数：0 → **0**　条目数：4 → 2

规则构成（换前）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN, warn/SHOWDANDLING, warn/SHOWDANDLING
规则构成（换后）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN

消失的规则类型：warn/SHOWDANDLING（属改善，不计为违规；判据只要求「不新增规则类型」且错误数为 0）

## 四、体检

隐患总数：1 → 1　error：0 → 0

## 五、约束保全

账本条目：**2** 条　类别：rail

违反：**0**（差分对/调试口/晶振/电源域/锁定网络 全部保持）

---

> 生成方式：`python -m src.report.eco --case case-e`。四类证据均从原始文件重算，不读缓存结论。
