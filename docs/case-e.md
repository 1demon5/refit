# Case E｜接口换代：Micro-USB → Type-C

> 前三类案例都是「一个换一个」，拓扑结构不变。
> 换代不一样：**新连接器引脚更多，还要凭空多出两颗器件**。所以这里考的是
> 「多出来的东西，能不能被计划逐条解释」。

---

## 一、夹具板

```
Micro-USB 供电小板（4 器件 / 5 网络）
J1 Micro-USB 5P ── VBUS ── C1 1uF ── GND
     ├─ D- (USB_DN)
     ├─ D+ (USB_DP)
     └─ GND
VBUS ── R3 1k ── D1 LED ── GND
```

J1 的实际脚名：`1:VCC`、`2:D-`、`3:D+`、`4:ID`、`5:GND`、`6:SHELL`。

---

## 二、Type-C 为什么不能"照脚号换"

Type-C 16P 的实际脚名（从库里读出来的）：

```
A4B9:VBUS   B4A9:VBUS          ← VBUS 有两脚
A1B12:GND   B1A12:GND  1,2,3,4 ← GND 有两脚 + 四个外壳脚
A6:DP1      B6:DP2             ← D+ 有两脚
A7:DN1      B7:DN2             ← D- 有两脚
A5:CC1      B5:CC2             ← Micro-USB 完全没有的 CC 脚
A8:SBU1     B8:SBU2
```

**一个网络要对多个脚**，这是和换芯（一对一）最本质的差别。

而且 CC1/CC2 **必须各接一颗 5.1k 下拉**，否则充电器根本不给 5V——这是 Type-C 的硬性要求，
Micro-USB 时代不存在。所以换代必然**新增两颗器件**。

---

## 三、换代计划（`evidence/case-e/upgrade.json`）

```json
{
 "replace": { "J1": { "new": "Type-C-16P",
    "map": { "A4B9":"VBUS", "B4A9":"VBUS",
             "A1B12":"GND", "B1A12":"GND", "1":"GND", "2":"GND", "3":"GND", "4":"GND",
             "A6":"USB_DP", "B6":"USB_DP",
             "A7":"USB_DN", "B7":"USB_DN",
             "A5":"N_CC1", "B5":"N_CC2" } } },
 "add": { "R4": { "value":"5.1kΩ", "pins": {"1":"N_CC1","2":"GND"} },
          "R5": { "value":"5.1kΩ", "pins": {"1":"N_CC2","2":"GND"} } }
}
```

新增网络 `N_CC1`、`N_CC2` 是计划里声明出来的——它们原来不存在。

---

## 四、校验：新增的东西必须全部可解释

```bash
python -m src.verify.upgradecheck --before evidence/case-e/g_before.json \
  --after evidence/case-e/g_after.json --spec evidence/case-e/upgrade.json
```

四条判据：

1. 老网络不能消失
2. 老成员不能丢（被换器件自身的引脚除外）
3. **新增成员只能来自计划声明的脚位**
4. **新增网络只能是计划声明的新网络**

实际输出：

```
换代计划：替换 ['J1']，新增 ['R4', 'R5']，声明新网络 ['N_CC1', 'N_CC2']

  新增网络 N_CC1：['J1.A5', 'R4.1']
  新增网络 N_CC2：['J1.B5', 'R5.1']
器件网络数：5 → 7
声明连接点：18 个

全部变化均可由换代计划解释。
判定：PASS　换代可解释（无计划外变化）
```

---

## 五、五类证据（ECO）

`cases/case-e/ECO.md`：

| 维度 | 结果 |
|---|---|
| 拓扑 | PASS　网络 5→7，声明连接点 18，未声明变化 **0** |
| 物料 | PASS　行 4→5，位号 4→6（新增 R4/R5 已声明），J1 四字段变 |
| 语法 | PASS　错误 0→0，条目 4→2（`SHOWDANDLING` 消失） |
| 约束 | PASS　账本 2 条 rail，违反 0 |
| 语义 | PASS　隐患 1→1，新增 0 |

BOM 原始行：

```
J1  MICRO5P      C9900018929  MICRO-USB-SMD_MICRO-21-P2-T3
J1  Type-C-16P   C9900216560  USB-C-SMD_GT-USB-7010E          ← 封装必然变
R4  5.1kΩ  TC0350B5101T5F  R0603                               ← 新增
R5  5.1kΩ  TC0350B5101T5F  R0603                               ← 新增
```

---

## 六、顺带改掉的三个判据

接口换代把之前只为"一对一换芯"写的判据都照出了毛病：

### 1. BOM 判据不允许"新增位号"和"封装变化"

第一次跑直接 FAIL：`BOM 位号集合发生变化`、`目标器件封装发生变化`。

**换代必然两样都发生。** 加了 `--allow-add R4,R5` 与 `--allow-footprint-change`：
- 允许**声明过**的新增位号，但不允许**丢失**任何位号
- 允许目标器件换封装（接口换代必然换），换芯场景仍然禁止

### 2. DRC 判据要求"规则构成完全一致"

换代后 `SHOWDANDLING`（悬空告警）**消失**了——因为 D+/D- 原来只有连接器一端，
换代后各接两个脚，不再悬空。**这是改善，却被判成违规。**

改成：错误数为 0，且**不新增**规则类型。允许规则类型消失。

### 3. `debug_if` 类约束按"被换器件"判

（这条是上一轮修掉的，但同类毛病）判据一旦假设"换的必是主控"，换个连接器就误报。

> 三次都是同一个教训：**判据里不要写死"这次改的是什么"**。改版有四种形态（换芯/换主控/异引脚/换代），
> 判据必须对四种都成立。

---

## 七、边界

| 项 | 说明 |
|---|---|
| 只做电气连接 | Type-C 的**外壳开孔、焊盘、装配高度**都在 PCB 侧，本次只做原理图；`开孔与坐标同步` 属 A3 的另一半，未做 |
| SBU1/SBU2 未接 | 只做 USB2.0（D+/D-），未做 USB3 的 TX/RX 差分对 |
| CC 只做下拉 | 未做 PD 协商（需要 CC 控制器芯片），本板是 5V 取电，下拉即够 |
| 旧引线未清理 | 被换掉的 J1 旧脚 `1:VCC` 等引线仍留在图上（已悬空），不影响网表 |

---

## 八、代码与证据

| 文件 | 职责 |
|---|---|
| `src/decide/addpart.js` | 新增器件原语（碰撞感知放置 + 按脚号连线） |
| `src/verify/upgradecheck.py` | 换代可解释性校验 |
| `evidence/case-e/upgrade.json` | 换代计划 |
| `evidence/case-e/{before,after}.raw` | 换代前后网表 |
| `evidence/case-e/bom/*.csv` | 换代前后 BOM |
| `evidence/case-e/upgradecheck.json` | 校验结果 |
| `tools/build-caseE.js` | 夹具构建 |
