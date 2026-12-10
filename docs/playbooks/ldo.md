# Playbook｜LDO / 稳压器换型

> 一句话：**换 LDO 的难点从来不是「能不能换」，而是 SOT-23-5 这一排五个脚，
> 各家 VIN / VOUT / GND / EN / BYP 的顺序不一样。** 引脚数对了、封装名对了，
> 接反了照样烧板子 —— 而原理图上看不出接反。

**这类改版的工具落点**：封装闸 + 引脚按名字重映射 + 越界检查 + 约束账本。
**不做的**：替你核数据手册的脚位定义（那要读 PDF，不读就不猜）。

---

## 一、你这句通常长什么样

```
把 U4 换成 AMS1117-3.3
把 U4 换成 TP4056
U4 换成 SGM2019-3.3
```

---

## 二、实测：它能给出什么

样本：官方四层参考板 `samples/official-4layer/board/rev3-4layer`，
`U4 = ME6211C33M5G-N`（SOT-23-5，6V 输入 / 3.3V / 500mA，板上唯一一颗 LDO）。

### 情形 A：目标型号不在库里

```bash
python -m src.agent "把 U4 换成 AMS1117-3.3" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 4 读源型号   自动  √   ME6211C33M5G-N　SOT-23-5_L3.0-W1.7-P0.95-LS2.8-BL
 5 查目标型号 自动  ×   AMS1117-3 不在库（22 个型号）
判定　NEED_INFO　缺信息　还差一项才能算
　· 已从本机工程扫到 13 个型号，其中没有 AMS1117-3
　· 补数据四条路：--lcsc <立创编号> / --pins-file <引脚表> /
                    --assume-same-pinout（你确认脚位一致） / 扫本机工程
```

**这是对的。** 内置库只有 22 个型号，`AMS1117-3` 不在其中 —— 它没有引脚表，
就不可能算重映射，硬算出来的是编的。

### 情形 B：目标型号在库、但封装不同

```bash
python -m src.agent "把 U4 换成 TP4056" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 6 封装闸   自动  ×   封装不同
判定　REFUSE　拒绝执行　存在硬冲突，不产出半成品计划
　· 封装不同：SOT-23-5_L3.0-W1.7-P0.95-LS2.8-BL ≠ ESOP-8_L4.9-W3.9-P1.27-LS6.0-BL-EP
　· 换封装等于重做 PCB，不在改版范围
```

TP4056 是充电 IC，不是 LDO —— 这里故意用一个「看起来像电源器件」的目标，
验的是封装闸会不会被型号名骗过去。它没有。

---

## 三、卡在哪（这三条别信工具）

| 卡点 | 为什么算不出来 | 你该怎么办 |
|---|---|---|
| **SOT-23-5 的脚位顺序** | 各家 LDO 的 5 个脚含义不同（`VIN/VOUT/GND/EN/BYP`、`VIN/GND/EN/NC/VOUT`…）。库里没有这颗型号时，脚位就是未知 | 用 `--assume-same-pinout` 之前**先看两颗的数据手册 Pin 图**；不想核就换同厂同系列 |
| **压差 / 电流 / 热** | 你只说了型号，没说负载电流与输入电压范围。压差不够、结温超标，网表全对也会掉压 | 按 `(Vin−Vout)×Iload` 估功耗，SOT-23-5 一般别超 0.5 W |
| **外围要不要跟着改** | 换成低压差型号，输入/输出电容的容值和 ESR 可能不再合适；有的型号要求特定 ESR | 工具会告诉你输入/输出各挂了哪几颗电容（去耦就近那节），但**不判 ESR** |

---

## 四、落地动作（人怎么做）

1. **补引脚表**，让工具能算：`--lcsc C12345`（客户端开着）/ `--pins-file pins.csv` / 扫本机工程
2. 拿到清单后逐条核：**VIN / VOUT / GND 三个脚有没有接反**（这是唯一会冒烟的一条）
3. 核对输入/输出电容是否满足新型号手册要求
4. 打样前用可调电源限流上电，先量 VOUT 再带负载

---

## 五、钉住它的测试

| 测试 | 盯的是什么 |
|---|---|
| `tests.test_agent.TestPipeline.test_footprint_gate_refuses` | 封装不同必须 REFUSE，不给半成品清单 |
| `tests.test_agent.TestPipeline.test_unverified_target_downgrades_to_hold` | `--assume-same-pinout` 未核验 → 降 HOLD 并写明「未核验」 |
| `tests.test_agent.TestParts.test_assume_same_is_marked_unverified` | 用户断言的脚位一致，必须标成「未核验」而不是当成事实 |

> 覆盖地图对应条目：绿档「封装闸」「引脚重映射」「越界检查」；黄档「库外型号」。
> 见 `docs/COVERAGE.md`。
