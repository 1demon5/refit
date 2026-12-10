# Playbook｜USB Type-C 接口

> 一句话：**Type-C 的 CC1/CC2 上挂着两颗 5.1k 下拉（Rd），那是 USB 规范的强制值，
> 不是「随手放的两颗电阻」。** 任何批量改值都会把它们卷进来 —— 改掉就不通电。

**这类改版的工具落点**：CC 下拉规格守卫（值窗口 + 不许改接）、连接器功能本体守卫、
删器件后的悬空处置、封装闸（换 Type-C 座子）。

---

## 一、你这句通常长什么样

```
把 4.7k 以上的电阻都换成 10k
删除 J1
把 J1 换成 TYPE-C-16P
把 R1 改成 10k
```

---

## 二、实测：四种结果各不相同

样本：`samples/official-4layer/board/rev3-4layer`
（`J1 = TYPE-C 16PIN 2MD(073)`，`R1/R2 = 5.1kΩ` 挂在 CC1/CC2 到地）。

### A. 批量改值 —— 把 CC 下拉从清单里剔掉，并说清为什么

```bash
python -m src.agent "把 4.7k 以上的电阻都换成 10k" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 3 圈定范围   自动 √   9 颗：R1–R9
 4 批量改值   自动 √   4 颗：R3–R6　4.7kΩ → 10kΩ
判定　HOLD
　· 已从可改清单里剔除 2 颗：
　　R1 是 Type-C CC1 的 sink 下拉（Rd），5.1k 是 USB Type-C 规格值（4.5.1.2.3），
　　不是普通电阻。改成 10kΩ 会破坏受电识别 —— 插上去 source 可能不供电。
　　要改端口角色请单独确认
　　（R2 同）
　· 另有 3 颗（R7、R8、R9）本来就已经是 10kΩ，不用改，也没算进清单与合计
```

**三个细节都值得注意**：
- 圈出 9 颗，改 4 颗 —— 中间**每一层筛掉谁**都写出来（CC 下拉 2 颗 + 本来就是对的值 3 颗）
- 引用了规范条目 **4.5.1.2.3**，不是「据说要 5.1k」
- 判 **HOLD** 而不是 GO：剩下的 4 颗确实能改，但整句结论里有权衡

### B. 删除连接器 —— REFUSE，逐条说清单

```bash
python -m src.agent "删除 J1" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
判定　REFUSE　拒绝执行　存在硬冲突，不产出半成品计划
　· 约束违反 2 条
　· VBUS 删完只剩 F1.1：删掉通往 J1 的那段走线，并把 F1.1 标成 NC；或让它改接到别的网络
　· CC1 删完只剩 R1.1：这是 Type-C 的 CC 检测通路，**不要标 NC、也不要改接别的网络**
　　—— 要保留端口功能就换成同规格 5.1k 下拉
　· USB_DP 删完只剩 U1.33：删掉通往 J1 的那段走线，把 U1.33 标成 NC
　· USB_DM 删完只剩 U1.32：（同上）
```

注意 CC1 那条措辞**和其它三条不同**：别的网说「标 NC 或改接」，CC 通路明确
「不要标 NC、不要改接」—— 因为改接会变成另一种端口角色（source），那是设计变更，不是删器件。

### C. 换 Type-C 座子 —— 封装闸直接拦

```bash
python -m src.agent "把 J1 换成 TYPE-C-16P" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 6 封装闸   自动 ×   封装不同
判定　REFUSE
　· 封装不同：USB-C-SMD_TYPE-C-16PIN-2MD-073 ≠ USB-C-SMD_GT-USB-7010E
　· 换封装等于重做 PCB，不在改版范围
```

库里还有一颗 `TYPE-C16PIN2MD(073)`（14 脚，与板上同封装）—— 换成它才会进到引脚重映射那一步。

### D. 单颗改 CC 下拉 —— 直接 REFUSE

```bash
python -m src.agent "把 R1 改成 10k" -p samples/official-4layer/board/rev3-4layer --no-write
```

```
 4 改值   自动 ×   R1 是 Type-C CC1 的 sink 下拉（Rd），5.1k 是 USB Type-C 规格值（4.5.1.2.3），
                   不是普通电阻。改成 10kΩ 会破坏受电识别 —— 插上去 source 可能不供电。
                   要改端口角色请单独确认
判定　REFUSE　拒绝执行　存在硬冲突，不产出半成品计划
```

窗口是 **5.1k ±10%**（4.59k ~ 5.61k）。想换料号但保持规格，就改成 5.1k 同容差的新料号；
真要做 source 端，那是 Rp 上拉，属于设计变更 —— 工具不替你改，要你明确说。

---

## 三、卡在哪

| 卡点 | 为什么算不出来 | 你该怎么办 |
|---|---|---|
| **是不是真的 Type-C 端口** | 靠「网络上挂着 CC1/CC2 + 器件封装名含 USB-C」推断。板上有 CC 网但不做受电（比如只做 device 模式）的，判据仍按 sink 走 | 如果这块板是 source 端，Rd 应该是 Rp（上拉到 VBUS）—— 这条工具不判，要你确认 |
| **E-Marker / PD 协商** | 只判 CC 上的电阻规格，不判 PD 控制器、VCONN | 有 PD 芯片的板子，CC 通路还有别的负载，工具看见的只是其中一颗 |
| **屏蔽壳 / 定位柱** | 座子的机械脚（SHIELD）在网表里常是空网络 | 换座子时机械焊盘要不要连地，看你的结构件 |
| **D+/D- 的串阻/ESD** | 只算连通与悬空，不判 ESD 器件是否够 | USB_DP/DM 上有没有 ESD、串阻多少，工具只报现状 |

---

## 四、落地动作

1. CC 下拉**保持 5.1k ±10%**：换料号可以，换值不行
2. 批量改值时先看「被剔除的清单」—— 剔掉的那几颗往往才是关键件
3. 删连接器后按逐条清单处理悬空网，**CC 通路不要标 NC**
4. 打样前用 USB 电流表看能不能正常握手取电

---

## 五、钉住它的测试

| 测试 | 盯的是什么 |
|---|---|
| `tests.test_batch.TestFunctionalGuards.test_cc_pulldown_batch_blocked` | 批量改值必须把 CC 下拉剔出去 |
| `tests.test_batch.TestFunctionalGuards.test_cc_delete_says_do_not_reroute` | 删 CC 下拉时不许说「改接别的网络」 |
| `tests.test_agent.TestPipeline.test_footprint_gate_refuses` | 换座子封装不同 → REFUSE |

> 覆盖地图：绿档「Type-C CC 下拉规格」「复位/BOOT/SWD/OSC 功能网」。
