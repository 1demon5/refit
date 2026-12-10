# Playbook｜晶振 / 负载电容

> 一句话：**负载电容是两颗串起来算的（CL = C1·C2/(C1+C2) + C杂散）。
> 拆一半不是「少一颗电容」，是把整个 CL 算错了。**

**这类改版的工具落点**：功能网识别（OSC_IN/OSC_OUT）→ 晶振本体丢失 → HOLD；
负载电容拆半 → HOLD；换同封装晶振 → 走完整换型链路 + 内核核对。

---

## 一、你这句通常长什么样

```
把 Y1 换成 X322512MSB4SI
把 Y1 换成 8MHz 的晶振
删除 C7
删除 C7、C8
```

---

## 二、实测

样本：`samples/official-4layer/board/rev3-4layer`
（`Y1 = X322512MSB4SI`，12MHz，4 脚贴片，负载电容 20pF；
`C7/C8 = 20pF`，分别挂在 `OSC_IN` / `OSC_OUT`）。

### A. 换同封装的晶振 —— 能算完整链路

```bash
python -m src.agent "把 Y1 换成 X322512MSB4SI" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 6 封装闸     自动 √   同封装 CRYSTAL-SMD_4P-L3.2-W2.5-BL，同 4 脚
 7 引脚踏勘   自动 √   4 脚：同信号 4 / 仅改名 0 / 电源角色不同 0 / 同脚位异信号 0
 8 重映射计划 自动 √   74 网络 / 计划 3 / 移位 0 · 保持 2 · 电源重分配 1 / 冲突 0
10 越界检查   自动 √   74 个网络，非 Y1 成员零变化
13 内核核对   人工 –   型号系列不在识别表里，内核差异需要你自己核对数据手册
硬件判定　GO
整机判定　HOLD　整机还要过固件这关，硬件对了≠能直接出货
```

**双判定在这里最有意义**：晶振是硬件件，接线全对（硬件 GO），
但换频率会改时钟树 → 固件、外设时序、USB 分频全得跟着重算（整机 HOLD）。

### B. 只删一颗负载电容 —— HOLD

```bash
python -m src.agent "删除 C7" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 7 约束账本   自动 √   11 条约束 / 违反 0
 9 判定       自动 ×
判定　HOLD　建议先看一眼
　· C7 是 OSC_IN 上唯一的负载电容。负载电容是按两颗串联（CL = C1·C2/(C1+C2) + 杂散）
　　折算的，删掉一颗，剩下的那颗单独承受整个 CL —— 频率会偏、起振余量会掉，
　　而板上不一定看得出来。要省器件就两颗一起按新 CL 重算，别只拆一半
```

**这条以前判 GO**，只在理由末尾附一句「晶振外围会跟着变 —— 要一起复核」。
网络层面确实全对（`OSC_IN` 还剩 `U1.5` 与 `Y1.1` 两个成员，不留悬空），
但「网络成立」和「晶振能起振」是两件事 —— 所以提级为 HOLD。

### C. 两颗一起删 —— 措辞必须换

```bash
python -m src.agent "删除 C7、C8" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
判定　HOLD
　· 这一批把晶振的负载电容一起删了（C7 与 C8）。晶振就没有负载电容了 ——
　　频率和起振余量都要按手册 CL 重新配（或换内置负载电容的型号），
　　不能靠「反正有两颗」推断
```

「剩下的那颗独自承受 CL」在两颗都删时不成立，所以措辞分成两套，且**同一件事只报一次**
（否则 C7、C8 各报一句，看起来像两个问题）。

### D. 按频率说，工具认不出来

```bash
python -m src.agent "把 Y1 换成 8MHz 的晶振" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 2 解析意图   自动 ×   换成哪个型号没写
判定　NEED_INFO
```

工具换型只认**型号**（`X322512MSB4SI` 里的 `12M` 它不解析成频率）。
说频率会被要求补型号 —— 这是对的：同一频率有 4 种封装、三种负载电容，
「8MHz」定不了要换哪一颗。

---

## 三、卡在哪

| 卡点 | 为什么算不出来 | 你该怎么办 |
|---|---|---|
| **CL 该取多少** | 只读出板上 C7/C8 = 20pF，不知道新晶振手册要多少 CL | 查手册 CL 公式：`C1 = C2 ≈ 2×(CL − C杂散)`，C杂散 一般按 3~5pF 估 |
| **起振余量 / 负阻** | 要晶振的 ESR 与 MCU 的 gm，都不在工程文件里 | 按 `gm > 4×ESR×(2πfC)²` 粗估，或直接打样测 |
| **是不是真晶振** | 靠网络名（OSC/XTAL）+ 器件前缀 `Y` 判 | 有源晶振（4 脚，一脚电源）会被当成无源晶振 —— 要自己确认 |
| **32.768kHz 的 RTC 晶振** | 同一套判据，但 CL 通常 6~12.5pF、负载是 `OSC32` 网络名 | 网络名不是 `OSC_IN` 的话，功能网表可能认不到（见覆盖地图） |
| **换频率的固件影响** | 时钟树在固件里，工程文件里没有 | 自己重算 PLL 分频与所有时序外设 |

---

## 四、落地动作

1. 换晶振：按清单改 3 条网络（`OSC_IN` / `OSC_OUT` / `GND`）
2. **换了频率或 CL 不同的型号 → 两颗负载电容一定重算**，别沿用旧值
3. 只删一颗负载电容 = 不做；要省器件就两颗一起删并按手册重配
4. 打样后先测起振（示波器看波形 + 频率），再跑固件

---

## 五、钉住它的测试

| 测试 | 盯的是什么 |
|---|---|
| `tests.test_batch.TestFunctionalGuards.test_last_load_cap_on_a_crystal_net_is_hold` | 删掉唯一那颗负载电容 → HOLD |
| `tests.test_batch.TestFunctionalGuards.test_a_second_cap_on_the_same_net_keeps_it_a_note` | 网上还有另一颗 C → 只是正常改值，不逼停 |
| `tests.test_batch.TestFunctionalGuards.test_deleting_both_load_caps_says_so_in_one_sentence` | 两颗一起删 → 措辞换掉，且不提「剩下的那颗」 |
| `tests.test_batch.TestFunctionalGuards.test_crystal_body_loss_is_hold_on_every_net` | 删晶振本体 → 两条网络都报「功能没了」 |
| `tests.test_ledger.TestLedger.test_crystal_losing_its_cap_is_caught` | 约束账本能抓到 XTAL 少负载电容 |
| `tests.test_agent.TestFourLayer.test_crystal_pins_match_by_function` | 真实板上换芯，晶振脚按功能角色匹配 → HOLD |

> 覆盖地图：绿档「约束账本」「复位/BOOT/SWD/OSC 功能网」；黄档「晶振按功能角色匹配」。
