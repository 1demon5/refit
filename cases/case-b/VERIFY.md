# Case B 验收单｜换主控：CH32V203C8T6 → GD32F303CCT6

> 与 Case A 的区别：Case A 换的是同一型号族的变体（只改料号）；Case B **换的是另一家厂商的芯片**，架构不同（RISC-V → ARM Cortex-M4），引脚命名体系完全不同。
>
> 判定标准：**换掉主控，48 个脚的位置不变，8 个网络的连接一个引脚都不能变。**

---

## 一、这块板是什么

一颗 CH32V203C8T6 + 最小外围，共 **11 个器件 / 8 个网络**：

```
        ┌───────── V33 ────────┬── VBAT(1) VDDA(9) VDD(24/36/48)
        │                      └── C1..C4 去耦 + R1 NRST 上拉
   U1 ──┼───────── GND ────────┬── VSSA(8) VSS(23/35/47)
        │                      └── 各电容地 + R2 下拉 + LED 阴极
CH32   ─┼───────── N_RST ────── U1.7 + R1 + C5
        ├───────── N_BOOT ───── U1.44 + R2
        ├───────── N_LED ────── U1.10(PA0) + R3
        ├───────── N_LEDA ───── R3 + D1
        ├───────── N_SWDIO ──── U1.34(PA13) + J1.3
        └───────── N_SWCLK ──── U1.37(PA14) + J1.4
```

未接的 36 个脚是没用到的 GPIO，属正常。

---

## 二、方式一 · 看结论（不用命令行）

### 引脚能不能对上？（48 脚逐个比）

```bash
cd D:\refit
python -m src.decide.pinmap
```

**实际输出**：

```
CH32V203C8T6  LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL  C3001172
GD32F303CCT6  LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL  C116151
封装一致：是　引脚数 48 / 48

判定分布：NAME_ONLY 18　SAME_SIGNAL 30

结论：48/48 脚主信号一致，0 脚需处理
```

**48 个脚全部对上**，其中 18 个只是写法不同（见下表），30 个连写法都一样。

### 换完之后连线变没变？

```bash
python -m src.verify.netdiff --before evidence/case-b/b2_before.raw \
                             --after  evidence/case-b/b2_after.raw --target U1 --label "Case B"
```

**实际输出**：

```
器件数　　11 / 11
网络数　　8 / 8
差异网络　0 个（无）

目标器件 U1
    换芯前：CH32V203C8T6　C3001172　LQFP-48(7x7)　48 脚
    换芯后：GD32F303CCT6　C116151　LQFP-48(7x7)　48 脚
    引脚名变化 22 处，例：{'2': ('PC13/TAMPER_RTC', 'PC13-TAMPER-RTC'), ...

判定：PASS　零意外差异
```

### 料真的换了吗？

```
U1     Comment            CH32V203C8T6  →  GD32F303CCT6
U1     Manufacturer Part  CH32V203C8T6  →  GD32F303CCT6
U1     Manufacturer       WCH(沁恒)      →  GigaDevice(兆易创新)
U1     Supplier Part      C3001172      →  C116151
封装串                    LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL（一字未改）
```

原始文件：`evidence/case-b/bom/before.csv` / `after.csv`（7 行 / 11 个位号）。

### DRC

| 工程 | 错误 | 警告 |
|---|---|---|
| `REFITCaseB0`（换芯前） | **0** | 3 |
| `REFITCaseB2`（换芯后） | **0** | 3 |

警告都是 `ATTRMATCHCODE` ×1（物料属性未同步）+ `CHECKFLOATPIN` ×2（未用 GPIO 与排针空脚）。

---

## 三、方式二 · 自己在客户端里核对

| 工程 | 代表 |
|---|---|
| `REFITCaseB0` | 换芯前：U1 = CH32V203C8T6 |
| `REFITCaseB2` | 换芯后：U1 = GD32F303CCT6 |

```
C:\Users\Administrator\Documents\LCEDA-Pro\projects\REFITCaseB0\REFITCaseB0.eprj3
C:\Users\Administrator\Documents\LCEDA-Pro\projects\REFITCaseB2\REFITCaseB2.eprj3
```

看三处：

1. **U1 的型号文字**：一个 `CH32V203C8T6`，一个 `GD32F303CCT6`
2. **U1 的引脚 1**：都在左上，都是 `VBAT`
3. **U1 周围 14 根引出线的网络名**：`V33 / GND / N_RST / N_BOOT / N_LED / N_SWDIO / N_SWCLK`，两边一样

---

## 四、这次真正难的地方

**难点不是连线，是「引脚怎么对上」。**

两颗料的符号引脚名，写法完全是两套：

| 脚号 | CH32V203C8T6 | GD32F303CCT6 |
|---|---|---|
| 5 | `OSC_IN/PD0` | `PD0-OSCIN` |
| 10 | `PA0/WKUP/ADC0` | `PA0-WKUP` |
| 24 | `VDD_VIO_1` | `VDD_1` |
| 34 | `PA13/SWDIO` | `PA13` |
| 48 | `VDD_VIO_3` | `VDD_3` |

分隔符一个 `/` 一个 `-`，AF 后缀一个有 `ADC0/DAC0/USB1DP` 一个基本没有。**字符串直接比，48 个脚一个都对不上。**

所以算法不是字符串匹配，而是**抽主信号**：

```
1) 按 / 和 - 切 token
2) 优先认 GPIO 名（PAx/PBx/PCx/PDx）——这是物理引脚的主身份
3) 其次认电源角色（VDD/VSS/VDDA/VSSA/VBAT），归一化拆脚编号（VDD_1 → VDD）
4) 按脚号对齐（同封装同脚号 = 同一块焊盘）
5) AF 后缀（ADC0/USB1DP/SWCLK）只作提示，不作判定依据
```

第 5 条是刻意的：**同一 GPIO 在不同型号上支持的复用功能可能不同，那属于功能核对，不是连线核对。** 混在一起判会导致大量误报。

18 处「仅命名不同」全部属于这一类，逐个列出、可审。

---

## 五、硬冲突必须拒绝（这是 A8 的实例）

拿一个 64 脚的型号当目标：

```bash
python -m src.decide.pinmap --to GD32F303RET6
```

```
CH32V203C8T6  LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL  C3001172
GD32F303RET6  LQFP-64_L10.0-W10.0-P0.50-LS12.0-BL  C116152
封装一致：否　引脚数 48 / 64

判定：REFUSE　拒绝执行
    理由：封装不同：LQFP-48 vs LQFP-64
    换封装等于换板（板框、焊盘、装配全部要改），超出 Refit 的改版范围。
    按设计原则，硬冲突必须拒绝执行，不做「尽力而为」的硬改。
```

进程退出码 **2**。**封装不同的第一道闸就拒绝，不做逐脚比对，不产出半成品工程。**

---

## 六、必须说清的边界

| 项 | 情况 |
|---|---|
| **这不是 A2 的「异引脚」场景** | 两颗料同为 LQFP-48，脚位一一对应，所以重映射表 14/14 都是「同脚号」。真正的异引脚重映射（脚号要变）尚未遇到真实案例。 |
| **未做外围参数重算** | 因为晶振、去耦、上下拉都挂在同一脚位上，且两颗料 HSE 均为 8MHz 级，本期结论是「无需变更」。**重算规则表（晶振负载电容、BOOT0、去耦颗数）还没实现**——它在异引脚场景才有实际意义。 |
| **AF 未核对** | 例如 PA11/PA12 的 USB、PB6/PB7 的 I2C，本次只保证「脚位与主信号对上」，**没有核对目标型号在这些脚上是否支持同样外设**。这是下一阶段（A7 拓扑语义等价）的工作。 |
| **旧引线残留** | 换芯时旧器件被删除，其引线留在图上成为带网名的悬空线段。不影响网表（同名即同网），但图面会变乱，后续应做清理。 |

---

## 七、一句话结论

**CH32V203C8T6 换成 GD32F303CCT6：48 个脚主信号全部对得上，14 个已连接脚同脚号重连，8 个网络成员零差异，BOM 只有 U1 四行字段变、封装串一字未改，DRC 0 错误且警告构成与换芯前一致。**

目标型号封装不同时，工具直接 REFUSE，不执行。
