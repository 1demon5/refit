# ECO 变更单｜Case B｜换主控：CH32V203C8T6 → GD32F303CCT6

- 目标器件：`U1`
- 判定：**PASS**（5 项可判，全部通过）

| 维度 | 该回答的问题 | 结果 |
|---|---|---|
| 拓扑 | 连线有没有被意外改动 | PASS　器件 11→11，网络 8→8，计划外差异 0 处 |
| 物料 | 料有没有真的换 | PASS　行 7→7，位号 11→11，变化字段 4 个（均在 U1） |
| 语法 | EDA 自己的检查过不过 | PASS　错误 0→0，条目 3→3 |
| 约束 | 不可动的东西有没有被碰 | PASS　账本 7 条（debug_if/locked/rail），违反 0 |
| 语义 | 电气裕量有没有被破坏 | PASS　隐患 0→0，新增 0 |

## 一、拓扑变更
差异网络：**0 个**（8 个网络逐引脚一致）

## 二、物料变更

| 位号 | 字段 | 换前 | 换后 |
|---|---|---|---|
| U1 | Comment | CH32V203C8T6 | GD32F303CCT6 |
| U1 | Manufacturer Part | CH32V203C8T6 | GD32F303CCT6 |
| U1 | Manufacturer | WCH(沁恒) | GigaDevice(兆易创新) |
| U1 | Supplier Part | C3001172 | C116151 |

## 三、DRC

错误数：0 → **0**　条目数：3 → 3

规则构成（换前）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN, warn/CHECKFLOATPIN
规则构成（换后）：warn/ATTRMATCHCODE, warn/CHECKFLOATPIN, warn/CHECKFLOATPIN

## 四、体检

隐患总数：0 → 0　error：0 → 0

## 五、约束保全

账本条目：**7** 条　类别：debug_if、locked、rail

违反：**0**（差分对/调试口/晶振/电源域/锁定网络 全部保持）

---

> 生成方式：`python -m src.report.eco --case case-b`。四类证据均从原始文件重算，不读缓存结论。
