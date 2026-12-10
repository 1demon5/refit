# Playbook｜I2C / SPI 上拉

> 一句话：**「把 I2C 上拉改了」这句话，工具必须先搞清楚板上的 I2C 到底叫什么网络 ——
> 它认的是网络名和引脚名，不认「I2C」这个功能名词。**

**这类改版的工具落点**：按网络圈器件（一条或并列几条取并集）+ 按类型筛 +
改值/加器件的沙盘推演 + 上拉电流估算 + 体检的「上拉高于供电上限」提醒。

---

## 一、你这句通常长什么样

```
把 I2C 的上拉电阻都改成 4.7k
把挂在 SDA1 上的电阻改成 3.3k
把 SCL1、SDA1 上的电阻都改成 2.2k
在 U5 的 SDA 上加一个 4.7k 上拉电阻到 3V3
```

---

## 二、实测：第一句会筛空，而且**它是对的**

样本：`samples/official-4layer/board/rev3-4layer`。

```bash
python -m src.agent "把 I2C 的上拉电阻都改成 4.7k" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 3 圈定范围   自动 ×   没圈到任何器件
判定　NEED_INFO
　· 条件「I2C」筛出 0 颗
　· 板上共 294 个器件
```

**为什么这是对的**：这块板的 IMU（`U5`）走的是 **SPI**，四个网络叫
`IMU_SCK` / `IMU_MOSI` / `IMU_MISO` / `IMU_CS`，板上根本没有叫 `I2C` 的网络或器件。
工具筛 0 颗不是坏了，是这块板没有。

> 但它**只说筛出 0 颗，没告诉你「板上其实有 SDA1/SCL1 这组 I2C」** ——
> 这是已知的粗糙处，见 `docs/COVERAGE.md` 黄档「通用功能名词」。

板上真实的 I2C 是两组引出：

| 网络 | 成员 | 上拉 |
|---|---|---|
| `SDA1` / `SCL1` | `R3` / `R4` + `U1` | 4.7kΩ，**上拉到 5V** |
| `SDA2` / `SCL2` | `R6` / `R5` + `U1` | 4.7kΩ，**上拉到 5V** |

### A. 按网络圈：一条

```bash
python -m src.agent "把挂在 SDA1 上的电阻改成 3.3k" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 3 圈定范围   自动 √   1 颗：R3
判定　GO　可以改
　· R3 从 4.7kΩ 改成 3.3kΩ：PCB 不用动、网络不用动，只有 BOM 要换料号
```

筛的过程都摆出来了：`挂在 SDA1 上 3 / 294` → `电阻 1 / 3` → `R3`。

### B. 按网络圈：并列两条取并集

```bash
python -m src.agent "把 SCL1、SDA1 上的电阻都改成 2.2k" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 3 圈定范围   自动 √   2 颗：R3–R4
 4 批量改值   自动 √   2 颗　4.7kΩ → 2.2kΩ　整批合计 9.4kΩ → 4.4kΩ
判定　GO
```

并集不是猜：两条网络都是你写的。写在括号里的是**每条命中几颗**
（`挂在 SCL1 / SDA1 上 4 / 294` → `电阻 2 / 4`）。

### C. 加一颗上拉 —— 连灌电流一起算

```bash
python -m src.agent "在 U5 的 SDA 上加一个 4.7k 上拉电阻到 3V3" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 3 新增器件   自动 √   R10　电阻 4.7kΩ　R0402　1→IMU_MOSI、2→3V3
判定　GO
　· R10 的 2 个脚全部挂在已有网络上（IMU_MOSI、3V3），位号 R10 是当前最小空号，
　　封装沿用板上同类器件的 R0402
　· 这条上拉在 3V3（3.3V）上最坏灌 0.702 mA 到 IMU_MOSI，最坏功耗 2.32 mW
　　—— 实际取决于负载是持续拉低还是高阻，电池供电的板子要按最坏情况算进去
```

注意两件事：
1. 说「U5 的 SDA」，工具落到的是 **`IMU_MOSI`** —— 按引脚名映射，不是你嘴里的功能名
2. 它**不编立创编号**：料号由你按阻值+封装选（`需要你动手` 第 4 步明说）

---

## 三、卡在哪

| 卡点 | 为什么算不出来 | 你该怎么办 |
|---|---|---|
| **「I2C」这种功能名词** | 工具认网络名/引脚名/型号，不认协议名。板上有 I2C 但网络叫 `SDA1`，它就筛不到 | 先查一遍网络名（`python -m src.mcp` 的 `refit_query` 或看原理图），再按网络说 |
| **上拉值该多大** | 取决于总线电容、速率、VDD。工具只算「这个值在 VDD 上灌多少电流」 | 按 `t_r ≈ 0.847·R·C_bus` 与 `I_ol` 两头卡；400kHz 常见 2.2k~4.7k |
| **上拉到 5V 而器件是 3.3V** | 引脚是否 5V 耐受是手册知识。工具只报 **warn**，不判 error | 查器件手册的 `V_IN` 绝对最大值；不 5V 耐受就上拉到 3V3 或加电平转换 |
| **总线拓扑** | 只算网络成员，不算走线长度、分支、地回流 | 高速 I2C 或长线要自己看 PCB |
| **多主 / 仲裁、时钟拉伸** | 不判 | 自己按协议要求确认 |

---

## 四、落地动作

1. 改值：按清单改 `Value`，**同时换 BOM 料号**（值改了料号不会自己变）
2. 加器件：按清单放置 → 接两条网络 → PCB 上自己布线（工具不代布线）
3. 复核上拉目标轨：**3V3 器件的总线上不要上拉到 5V**
4. 打样后用示波器看上升沿，别只看「能通信」

---

## 五、钉住它的测试

| 测试 | 盯的是什么 |
|---|---|
| `tests.test_batch.TestSelector.test_net_filter` | 按网络筛 |
| `tests.test_batch.TestSelector.test_net_list_is_a_union` | 并列两条必须取并集 |
| `tests.test_batch.TestSelector.test_net_list_names_the_missing_one` | 并列里有一条不存在 → 点名是哪条，不拿剩下那条去圈 |
| `tests.test_batch.TestBatchIntent.test_a_net_name_is_not_taken_as_a_designator` | `SDA1` 是网络名，不能被认成位号 |
| `tests.test_batch.TestBatchIntent.test_two_nets_in_one_sentence_are_both_kept` | 两网络都要保留 |
| `tests.test_agent.TestFourLayer.test_net_scope_picks_the_parts_on_that_net` | 真实四层板端到端：SDA1 → R3 |
| `tests.test_agent.TestFourLayer.test_a_missing_net_is_named_not_silently_dropped` | 写错网络名 → 明说 |

> 覆盖地图：绿档「批量条件漏斗」；黄档「上拉电流」「上拉高于供电上限（warn）」。
