# 真实句子集：这句话会得到什么结论

> 这一页全是**真跑过**的句子，不是设计稿。每条都能自己复现：
>
> ```bash
> python -m src.agent "<句子>" -p samples/official-4layer/board/rev3-4layer --no-write
> ```
>
> 工程是官方四层参考板（294 器件 / 74 网络 / 717 引脚，CH32V203C8T6 + Type-C + IMU + 12MHz 晶振）。
> `--no-write` 保证一个字节都不落盘。

---

## 一、GO · 计划成立，按清单落地

| 句子 | 结论 | 为什么是 GO |
|---|---|---|
| `把挂在 SDA1 上的电阻改成 3.3k` | GO | 圈到 R3 一颗，改值不动连接，越界零变化 |
| `把 SCL1、SDA1 上的电阻都改成 2.2k` | GO | 两条网络并集圈到 R3/R4，整批合计 9.4kΩ → 4.4kΩ |
| `把 R3-R6 都改成 2.2k` | GO | 连续区间 4 颗，全部只改 value 字段 |
| `在 U5 的 SDA 上加一个 4.7k 上拉电阻到 3V3` | GO | 加 R10，两端都落在已有网络；同时算出最坏灌 0.702 mA / 2.32 mW |
| `把 Y1 换成 X322512MSB4SI` | 硬件 GO / 整机 HOLD | 同封装同 4 脚，3 条网络上重映射；但换晶振要重算时钟树 |

> **GO 的意思**是「这句话本身算完了、清单能照着做」，不是「改完板子一定好」。
> 电气后果（去耦、储能、负载电容、固件）分别由下面的 HOLD 条目接手。

---

## 二、HOLD · 计划成立，但有一处要你判断

| 句子 | 结论 | 要你判断什么 |
|---|---|---|
| `把 U1 换成 GD32E230C8T6` | HOLD | 22 条网络重映射、越界零变化、11 条约束全过 —— 但内核从 RISC-V 变 Cortex-M23，固件必须重写；另有 2 个脚按功能角色匹配（OSC_IN/OSC_OUT），外围取值要复核 |
| `删除 C7` | HOLD | C7 是 `OSC_IN` 上唯一的负载电容。删掉后剩下那颗独自承受整个 CL，频率会偏、起振余量掉 |
| `删除 C7、C8` | HOLD | 两颗一起删 = 晶振没有负载电容，要按手册 CL 重配（措辞与单删不同，且只报一次） |
| `把 4.7k 以上的电阻都换成 10k` | HOLD | 圈出 9 颗、改 4 颗：R1/R2 是 Type-C CC 下拉（5.1k，规范 4.5.1.2.3）被剔除；R7/R8/R9 本来就是 10k 不算进清单 |
| `把 22uF 的电容都改成 1uF` | REFUSE | 见下：三颗全被储能电容守卫拦下 |

---

## 三、REFUSE · 存在硬冲突，不产出半成品清单

| 句子 | 拦在哪 |
|---|---|
| `把 U4 换成 TP4056` | 封装不同：`SOT-23-5` ≠ `ESOP-8`。换封装等于重做 PCB |
| `把 J1 换成 TYPE-C-16P` | 封装不同：`USB-C-SMD_TYPE-C-16PIN-2MD-073` ≠ `USB-C-SMD_GT-USB-7010E` |
| `删除 J1` | 约束违反 2 条；且 CC1 通路明确「不要标 NC、不要改接」——改接就变成另一种端口角色 |
| `把 R1 改成 10k` | R1 是 CC1 sink 下拉（Rd），5.1k 是 Type-C 规格值，改 10k 会破坏受电识别 |
| `把 22uF 的电容都改成 1uF` | 三颗都是 LDO 输入/输出储能电容，全部拦下 → 全批被拦 = REFUSE（不是 NEED_INFO） |

> **为什么全批被拦要判 REFUSE 而不是 NEED_INFO**：NEED_INFO 读起来像「我没听懂」，
> 而这里听懂了 —— 你的每一颗都算过，结论是「这一批不能改」。两者措辞不同，用户下一步动作也不同。

---

## 四、NEED_INFO · 缺一项才能算（不猜）

| 句子 | 缺什么 | 为什么不猜 |
|---|---|---|
| `把 I2C 的上拉电阻都改成 4.7k` | 认不出 `I2C` | 这块板 IMU 走 SPI，没有叫 I2C 的网络。工具筛 0 颗并明说；**不退回按类型粗筛**（那样会圈全板电阻） |
| `把 Y1 换成 8MHz 的晶振` | 没给型号 | 同一频率有 4 种封装、三种 CL，「8MHz」定不了换哪一颗 |
| `把 U4 换成 AMS1117-3.3` | 型号不在库 | 内置 22 个型号，没有它的引脚表 —— 没有引脚表就不可能算重映射 |
| `把 U5 换成 ICM-42688-P` | 型号不在库 | 同上；给了 `--lcsc` / `--pins-file` / `--assume-same-pinout` 四条补数据路径 |
| `把挂在 NOPE 上的电阻改成 1k` | 网络不存在 | 直说「板上没有网络 NOPE，共 74 条网络」，不退回全板 |
| `把 SCL1、NOPE 上的电阻都改成 2.2k` | 两条里错一条 | 点名是哪条错；**不拿剩下那条去圈**（圈出来会比你以为的少） |
| `右边那颗小电容别要了` | 指代 | 单句解析看不到上下文；开了 `REFIT_LLM_INTENT=1` 时模型也只能补**动作**，定位还是要你说位号 |

---

## 五、这张表在守什么

| 守的东西 | 谁在盯 |
|---|---|
| 结论措辞与判定一致（GO 不能带「可能有问题」） | `tests/test_agent.py` 各 Test* 的 `verdict` 断言 |
| 每一层筛掉谁都要说出来 | `tests.test_batch.TestSelector` 全部 |
| 网络名不被当位号、并列网络取并集 | `tests.test_batch.TestBatchIntent.test_a_net_name_is_not_taken_as_a_designator` 等 2 条 |
| 认不出时不退回粗筛 | `tests.test_batch.TestSelector.test_a_protocol_name_finds_nothing_rather_than_everything` |
| 晶振负载电容拆半要 HOLD | `tests.test_batch.TestFunctionalGuards` 的 4 条晶振测试 |
| 判定与能力边界一致 | `tests/test_coverage.py`（表不能比代码乐观） |

想跟着某一类改版做完整流程，看 [`docs/playbooks/`](playbooks/)：
[LDO](playbooks/ldo.md) · [MCU 换型](playbooks/mcu.md) · [USB-C](playbooks/usbc.md) ·
[I2C/SPI 上拉](playbooks/i2c.md) · [晶振](playbooks/crystal.md)。
