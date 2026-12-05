# Case B｜换主控：CH32V203C8T6 → GD32F303CCT6

> 与 Case A 的本质区别：Case A 换的是同型号族变体，**符号同、引脚同名**；
> Case B 换的是另一家厂商、另一个架构（RISC-V → ARM Cortex-M4），**引脚命名体系完全不同**。
> 所以 Case B 考的是一件事：**如何把两套命名映射成同一套「主信号」，再判断连线要不要动。**

---

## 一、夹具工程

| 项 | 值 |
|---|---|
| 工程 | `REFITCaseB0`（换芯前）／`REFITCaseB2`（换芯后） |
| 器件 | 11（U1 + C1–C5 + R1–R3 + D1 + J1） |
| 网络 | 8（V33 / GND / N_RST / N_BOOT / N_LED / N_LEDA / N_SWDIO / N_SWCLK） |
| 引脚 | 72（其中 U1 48 脚，已连接 14 脚，其余为未用 GPIO） |
| 构建脚本 | `tools/build-caseb.js`（全部按**脚号**连线，不按脚名） |

为什么按脚号连线：MCU 符号的引脚名带一长串 AF 后缀（`PA0/WKUP/ADC0`），按名匹配极易错配；
脚号是物理身份，稳定可靠。

---

## 二、引脚比对（Case B 的核心算法）

```
python -m src.decide.pinmap [-v] [--from CH32V203C8T6] [--to GD32F303CCT6]
```

### 算法：抽主信号

```
1) 按 '/' 和 '-' 切 token
2) 优先认 GPIO 名（PAx/PBx/PCx/PDx）——物理引脚主身份
3) 其次认电源角色（VDD/VSS/VDDA/VSSA/VBAT），归一化拆脚编号（VDD_1 → VDD）
4) 按脚号对齐（同封装同脚号 = 同一块焊盘）
5) AF 后缀（ADC0 / USB1DP / SWCLK）只作提示，不作判定
```

第 5 条是刻意设计：同一 GPIO 在不同型号上支持的复用功能可能不同，**那属于功能核对，不是连线核对**。
混在一起判会产生大量误报，而误报会直接毁掉工具的可用性。

### 结果

| 项 | 值 |
|---|---|
| 封装 | 两者同为 `LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL` |
| 引脚数 | 48 / 48 |
| `SAME_SIGNAL`（连写法都一样） | 30 |
| `NAME_ONLY`（主信号同、写法不同） | 18 |
| `CONFLICT` / `ROLE_DIFF` / `MISSING` | **0** |

命名差异典型样本：

| 脚 | CH32 | GD32 |
|---|---|---|
| 5 | `OSC_IN/PD0` | `PD0-OSCIN` |
| 10 | `PA0/WKUP/ADC0` | `PA0-WKUP` |
| 24 | `VDD_VIO_1` | `VDD_1` |
| 34 | `PA13/SWDIO` | `PA13` |
| 48 | `VDD_VIO_3` | `VDD_3` |

> 说明：CH32 的 `VDD_VIO` 表示该脚兼作 VDD 与 VIO；GD32 直接写 `VDD`。电气上都是接 3.3V，
> 归一化为 `VDD` 后可比。

证据：`evidence/case-b/pinmap.json`（48 行逐脚明细）

---

## 三、换芯执行

### 重映射表

对 U1 上**已连接**的 14 个脚，按主信号查目标脚号。规则：**同脚号优先**（消解电源脚多候选）。

结果：**14/14 都是同脚号**——两颗料脚位一一对应，连线不用改位置。

证据：`evidence/case-b/remap_plan.json`

### 执行链

```
删旧 U1 → 放在原坐标（碰撞检查：offset 0,0，无冲突）
        → 落盘 → 重新读引脚几何（48 脚）
        → 按目标脚号逐脚重连 14 个（0 遗漏）
```

输出：

```json
{"steps":["old pins: 48","remove: true","placed @offset 0,0",
          "pin geometry re-read: 48，位置有变化 0"],
 "connected":14,"miss":[],"offset":[0,0]}
```

### 网表比对

```
器件数　　11 / 11
网络数　　8 / 8
差异网络　0 个（无）
判定：PASS　零意外差异
```

证据：`evidence/case-b/b2_before.raw` · `b2_after.raw`

---

## 四、BOM 与 DRC

### BOM（`REFITCaseB0` vs `REFITCaseB2`）

| 项 | 换芯前 | 换芯后 |
|---|---|---|
| 行数 | 7 | 7 |
| 位号数 | 11 | 11 |
| 位号集合 | — | 完全一致 |
| 变化字段 | — | 仅 U1：Comment / Manufacturer Part / Manufacturer / Supplier Part |

```
U1  CH32V203C8T6  WCH(沁恒)              C3001172  LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL
U1  GD32F303CCT6  GigaDevice(兆易创新)   C116151   LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL
```

封装串一字未改。

### DRC

| 工程 | 错误 | 警告 | 构成 |
|---|---|---|---|
| `REFITCaseB0` | **0** | 3 | `ATTRMATCHCODE` ×1 + `CHECKFLOATPIN` ×2 |
| `REFITCaseB2` | **0** | 3 | 同上 |

---

## 五、拒绝路径（A8 的实例）

```
python -m src.decide.pinmap --to GD32F303RET6

CH32V203C8T6  LQFP-48 (48 脚)
GD32F303RET6  LQFP-64 (64 脚)
判定：REFUSE　拒绝执行
    理由：封装不同
    换封装等于换板，超出 Refit 的改版范围
```

**封装是第一道闸，不通过就不做逐脚比对，不产出半成品工程。** 退出码 2。

---

## 六、踩的坑（第 9 个假成功）

第一版换芯后，`GND / N_RST / V33` 三个网络各丢了 1 个引脚（`U1.8 / U1.7 / U1.1`），
而 `connectPin` 对这三条线**都返回了 ok**。

根因：**刚 `add` 完器件就立刻读 `getGeometry`，坐标还没稳定**，线画到了错误位置；
落盘后表现为引脚悬空。同一段代码在两个不同时刻对同样三个脚重画，就接上了。

修复（`src/decide/replace.js`）：

```js
await __EDA__.persist(projectId);          // 先等落盘
const newPins = await __EDA__.pinsOf(...); // 再重读引脚几何
```

修复后在干净工程 `REFITCaseB2` 上一次性复现：`pinsMoved: 0`、差异网络 0。

> 这是第 9 次"API 说成功但结果是错的"。共同点始终一样：**异步结构没就绪就取了数据**。
> Refit 的每个写操作都必须带「等就绪 → 重读 → 校验」三步，不能只看返回值。

---

## 七、边界（不夸大）

| 项 | 说明 |
|---|---|
| 不是「异引脚」场景 | 两颗料同为 LQFP-48、脚位一一对应，重映射表 14/14 同脚号。真正的异引脚重映射（脚号要变）尚无真实案例。 |
| 未做外围参数重算 | 晶振、去耦、上下拉都挂同一脚位，本期结论「无需变更」。重算规则表（晶振负载电容、BOOT0、去耦颗数）尚未实现。 |
| AF 未核对 | 只保证脚位与主信号对上，未核对目标型号在同脚位上是否支持同样外设（USB/I2C/SPI）。属下一阶段 A7。 |
| 旧引线残留 | 换芯删器件后，其引线留在图上成为带网名的悬空线段。不影响网表，但图面变乱。 |

---

## 八、代码与证据

| 文件 | 职责 |
|---|---|
| `src/decide/pinmap.py` | 引脚主信号比对 + 封装硬闸 → 逐脚判定 |
| `src/decide/replace.js` | 删旧 → 碰撞感知放置 → 落盘重读 → 逐脚重连 |
| `src/verify/netdiff.py` | 两份网表逐网络比对（通用，可指定目标位号） |
| `src/verify/bom.py` | BOM 导出与位号级比对 |
| `src/verify/drc.py` | 分页 DRC + 去重 + 错误/警告分类 |
| `tools/build-caseb.js` | 夹具板构建（按脚号连线） |
| `evidence/case-b/` | pinmap.json / remap_plan.json / b2_*.raw / drc_*.json / bom/*.csv |
