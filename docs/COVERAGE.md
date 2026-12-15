# 判据覆盖地图：哪些结论能信、哪些要人看、哪些不做

> 一句话：**工具说「GO」只覆盖它算得出来的那部分。**这张表是它的能力边界，
> 不是免责声明 —— 每一档都写清「凭什么」，你可以逐档去验。

**这张表是自检的**：绿档每一条都钉着一条测试（`tests/...`），
`tests/test_coverage.py` 会逐条去核对这些测试还在不在。
判据被改软、测试被删、条目被挪走，单测立刻红 —— 表不会比代码更乐观。

---

## 绿 · 能信（自动判定，有明确依据，可复算）

| 判据 | 怎么算的 | 它真拦下过什么 | 钉住它的测试 |
|---|---|---|---|
| **封装闸** | 按**几何**比封装：族 / 脚数 / 体长 L / 体宽 W / 脚距 P / 跨距 LS（`src/decide/footprint.py`）。任一边解析不出这几个字段就退回字符串全等 —— 宁可错拒，不许错放 | 「把 J1 换成 CH32V203C8T6」：连接器换 MCU，族不同，REFUSE，不给半成品清单。**反向也修过一次假拒绝**：`LQFP-48_48P-L7.0-…` 与 `LQFP-48_L7.0-…` 其实是同一个封装，以前按字符串比把 CH32V103C8T6 挡在门外 | `tests.test_agent.TestPipeline.test_footprint_gate_refuses`<br>`tests.test_footprint.TestSame.test_the_48p_spelling_is_the_same_package` |
| **引脚重映射** | 按信号名逐脚对应（同名保持 / 异名移位），电源脚按脚名重分配（`src/decide/remap.py`） | CH32V203 → GD32E230：5 个 VDD 脚重分配成 4 个、4 个 VSS 成 3 个，多出的 35/36 脚进 dropped 而不是悄悄丢掉 | `tests.test_agent.TestSandbox.test_power_pins_reallocated`<br>`tests.test_agent.TestSandbox.test_dropped_pins_recorded` |
| **越界检查** | 沙盘合成后，除被换器件外网络成员一格都不许动（`sandbox.diff_outside`） | 任何一条网络多出/少了别人家的脚 → 直接 REFUSE，不出计划 | `tests.test_agent.TestSandbox.test_no_out_of_scope_change` |
| **约束账本** | 差分对 / 调试口 / 晶振 / 电源域 / 锁定网，改前改后逐条对照（`src/constraints/ledger.py`） | 改完 N_RST 少了上拉、XTAL_IN 少了负载电容、调试网整条消失 —— 三种都报违反，不是「网表 diff 没变」就算过 | `tests.test_ledger.TestLedger.test_losing_a_reset_pullup_is_caught`<br>`tests.test_ledger.TestLedger.test_crystal_losing_its_cap_is_caught`<br>`tests.test_ledger.TestLedger.test_net_disappearing_is_caught` |
| **电气体检** | 上拉 / 下拉 / 单成员网 / 去耦 / 耐压 / 供电范围等规则，改前改后差分，新增隐患单列（`src/health/`） | 注入 12 项缺陷全检出；三块评测板与官方四层样本（294 器件）**error 0**；官方样本上 4 条「上拉高于器件供电上限」如实报 **warn**（引脚是否 5V 耐受要查手册，不判 error） | `tests.test_agent.TestHealthBench.test_injected_defects_are_all_found`<br>`tests.test_agent.TestHealthFalsePositives.test_five_volts_on_a_six_volt_part_is_not_an_error`<br>`tests.test_agent.TestHealthFalsePositives.test_pullup_above_supply_is_a_warning_not_an_error` |
| **铜连通** | 按 `.epcb2` 走线几何算每个网络是否真的连上（网表对 ≠ 铜连上） | J1 上移 135 mil、走线没跟上：网表还是对的，铜已经断了。**板子 0 条走线 / 0 块覆铜时一律不判**——那是「还没布」，不是「布错了」（真工程里导入 PCB 只画飞线的很常见） | `tests.test_agent.TestFourLayer.test_all_nets_connected`<br>`tests.test_agent.TestConnectivityLayers.test_unrouted_board_is_not_called_broken` |
| **引脚末端重合** | 两个引脚端点落在同一点 → 静默短路（`src/verify/pinshort.py`） | BREATH555caseA 的 `J1.A5/U3.1`、`J1.A9/U3.2` 把 `N_CC1↔GND`、`VBUS↔N_PROG` 合并；网络没解析出来时按「无法判定」报风险，不当无害 | `tests.test_agent.TestPinShortJudge.test_two_nets_is_a_short`<br>`tests.test_agent.TestPinShortJudge.test_unknown_net_is_not_called_safe` |
| **板框 / 开孔 / 接口贴边** | 板框尺寸、USB 口到板边距离、是否需要开孔（`src/verify/board.py`） | REFITCaseE：板框读得出、接口位置认得出，接口埋在板内如实报 FAIL | `tests.test_agent.TestBoardReport.test_outline_and_interfaces_are_read` |
| **Type-C CC 下拉规格** | CC1/CC2 + 值 5.1k±10% + 接 Type-C → 规格件，改超窗口/删除一律拦下（`src/decide/functional.py`） | 「把 4.7k 以上的电阻都换成 10k」里的 R1/R2（5.1k CC 下拉）从可改清单剔除；删 R1 时明说「不要标 NC、不要改接别的网络」 | `tests.test_batch.TestFunctionalGuards.test_cc_pulldown_batch_blocked`<br>`tests.test_batch.TestFunctionalGuards.test_cc_delete_says_do_not_reroute` |
| **复位 / BOOT / SWD / OSC 功能网** | 功能本体（SW/Y/J）丢失 → HOLD，明说丢了哪个功能（同上） | 「删除 SW1、SW2、SW3」不再只报 KEY 悬空，而是报「复位键 / BOOT 选择键丢了」 | `tests.test_batch.TestFunctionalGuards.test_reset_button_function_loss`<br>`tests.test_batch.TestFunctionalGuards.test_boot_button_function_loss` |
| **去耦就近** | 删电容后，按 PCB **焊盘最近边**算这条轨上 **8 mm 内**还剩几颗高频去耦（≤1µF）（同上） | 删 C5（1µF）：U4.1（VIN）/U4.3（CE）/U3.28（VDD）8 mm 内一颗高频去耦都不剩，最近的同类电容在 9.1 mm 外。删 C2（100nF）：离它 3.7 mm 的 U2.28（VDD）就没有就近去耦了，下一颗在 44 mm 外 | `tests.test_batch.TestDecouplingCounts.test_bulk_cap_does_not_count_as_hf`<br>`tests.test_batch.TestDecouplingRadius.test_last_cap_at_the_pin_is_reported`<br>`tests.test_batch.TestDecouplingPadBasis.test_cap_at_pin_one_of_a_big_package_is_near` |
| **批量条件漏斗** | 每层筛了几颗、剩几颗全部报出来；筛空说「上一步还剩谁」（`src/decide/selector.py`） | 「4.7k 以上的三颗」实际圈出 5 颗 → 反问而不是自己挑三颗 | `tests.test_batch.TestBatchExpression.test_count_mismatch_asks_instead_of_picking` |
| **RC 支路的两半** | 删 / 改信号网上的 C 或 R 时，同一条**非电源、非功能网**上还挂着另一半 → 判 HOLD；两边都有值就报时间常数 τ（`src/decide/functional.py`） | 555 板「删除 C1」（10µF）本来判 GO、清单照出；现在认出 `N_TIM` 上 R2 + C1 是定时支路（τ≈2.2 s），判 HOLD —— 网络成员一个不少，555 的定时没了 | `tests.test_batch.TestSemanticGuards.test_deleting_half_of_an_rc_branch_is_hold` |
| **I2C 上拉** | SCL / SDA 上的电阻：唯一一条上拉被删 → HOLD；上拉**变大** → HOLD（t_r≈0.847·R·Cb，上升沿变慢）；变小只给 note（时序安全那侧，但灌电流变大）（同上） | 四层板删 R3（`SDA1` 唯一上拉）→ HOLD；把 R5 改 10k → HOLD；改 3.3k → 只提示，不抬判定 | `tests.test_batch.TestSemanticGuards.test_deleting_the_only_i2c_pullup_is_hold` |
| **LED 矩阵点** | LED / D 前缀且网名含 `ROW`/`COL`/`SEG`/`COM` → 删改判 HOLD，明说扫描表与固件坐标映射要一起改（同上） | 四层板「删除 LED5」本来判 GO；现在认出它挂在 `COL4`/`LROW0` 上 —— 行/列网络都成立，但显示少一个像素 | `tests.test_batch.TestSemanticGuards.test_deleting_a_matrix_pixel_is_hold` |
| **同型号换型 = 空操作** | 源型号 == 目标型号 → 立刻停，判 HOLD「本来就是这颗」，不跑重映射（`src/agent/pipeline.py`） | 「把 U4 换成 ME6211C33M5G-N」以前会跑完 22 条网络重映射再报「换成了」，看着像做成了；现在 4 步内停住 | `tests.test_agent.TestFourLayer.test_swapping_to_the_same_part_is_a_noop` |
| **写回副本** | 只写**副本**：复制工程 → 在原始行上定点改 `.esch2`（改值要复制器件定义并改指针；删除要连 PCB 记录一起删）→ 回读比对（`src/emit/`） | 四层样本「把 C13 改成 1uF」：改 2 行 / 删 2 行 / 增 4 行，**共用同一器件定义的另 8 颗 100nF 一动不动**；「删除 R7」：原理图 29 行 + PCB 4 行，引线与铜一行没动；两次原工程哈希都没变 | `tests.test_emit.TestWritebackOnRealProject.test_revalue_touches_one_component_and_proves_it` |
| **同脚位换型写回** | 换型先证「网络成员一条不变」；证不了就**拒写且不建副本**。写回 = 复制一份器件定义、换成目标料、实例改指针与型号/料号/厂商三个字段；PCB 侧同时改 `Device` 属性与 `DeviceName`。符号 / 封装 / 3D / 连线一概不动（`src/emit/records.py` `clone_device_as_part`） | 四层样本「把 U1 换成 STM32F103C8T6」：74 条网络成员逐条不变、294 颗器件一颗不少，料号 C3001172→C8734；共用同一份定义的 U2/U3 仍是 HT16K33A-28SOP；原理图改 4 / 删 4 / 增 6 行，PCB 改 2 / 删 2 / 增 4 行，原工程哈希未变。「把 U1 换成 GD32E230C8T6」（少 2 个电源脚）直接拒写：`3V3`、`GND` 成员会变，连副本目录都不建 | `tests.test_emit.TestSwapWriteback.test_same_pinout_swap_keeps_every_net` |
| **掉脚上的铜** | 换型有脚位被撤时，现读 PCB 算：贴着该焊盘的**同网走线段**（端点落在焊盘框内才算，从上方路过的不算）、每段长度与层，以及剪掉后远端是落在过孔 / 另一段走线 / 同层铜皮 / 认不出来（`src/verify/rewire.py`） | 「把 U1 换成 GD32E230C8T6」撤掉 36、35 两脚：`U1.36`（3V3）上 1 段 80.7 mil，远端接着一个还有 4 段 3V3 的过孔 → 剪完不留孤孔；`U1.35`（GND）上 1 段 37.4 mil，远端接另一段同网走线 → 剪到焊盘为止 | `tests.test_rewire.TestOnRealProject.test_the_3v3_pad_has_exactly_one_stub_going_to_a_via` |
| **换脚后的重连草稿** | 换脚的网络，从**新焊盘**接回原来的铜：原铜当「已经连好的那一半」，旧焊盘封上不许抄近路，被占焊盘上的铜单独列进剪线清单；8/8 与 6/6 各布一遍，布不通/压线都要说出是谁挡的；图落 `drafts/<网络>.svg`（`src/draft/router.py`） | 「把 U1 换成 STM32G0B1CBT6」（真引脚表）：15 条挪动网络，**8/8 补出 12 条、6/6 补出 14 条**；`IMU_INT2` 两列都不通（8/8 离 IMU_MOSI 差 0.04 mil、6/6 差 5.04 mil）；12 张 SVG + `drafts.json` 落在 RUN 目录，RUN.md 表里点得开 | `tests.test_swap_pins.TestReconnectDrafts.test_b_segment_judge_at_least_five_drafts` |
| **草稿不许穿过旧焊盘** | 换芯之后旧焊盘归别的网络；草稿若从它身上抄近路，落到板上就是短路。旧焊盘整块封上，路径只能接到它**外面**的铜（`src/draft/router.py`） | `IMU_SCK` 从 26 接到 25：草稿 16.8 mil、0 违规，端点全在 U1.26 焊盘框外；若放开这条，16 mil 的线会直接压过换主控后归 NRST 的 U1.26 | `tests.test_swap_pins.TestRerouteRule.test_the_draft_never_cuts_across_the_old_pad` |
| **晶振按用途对，不按名字对** | 脚名带复用时（`OSC_IN/PD0`），先按功能角色找目标的晶振脚，再退回信号名（`src/decide/remap.py` 的 `FIXED_ROLES`） | CH32V203 → STM32G0B1：按名字会把晶振接到 **38 脚的 PD0**（那里只是普通 GPIO，没有振荡器），计划看着成立、板子一定是死的；改后接到 8 脚 `PF0-OSC_IN` / 9 脚 `PF1-OSC_OUT` | `tests.test_swap_pins.TestRealPinTable.test_oscillator_goes_to_an_oscillator_pin_not_a_gpio` |
| **抢脚检测** | 两条不同网络被排到同一个目标脚 → 两条一起撤出计划、标「未定」，不替人挑赢家；判定直接 REFUSE（`src/decide/remap.py`） | STM32G0B1 的 36 脚是 `PA14-BOOT0`：SWCLK 按名字对上、BOOT0 按功能对上，两条都要它。改前计划把两条都塞进去、沙盘还「越界零变化」；现在报抢脚 + 约束账本 K02（SWD 少一条）→ REFUSE | `tests.test_swap_pins.TestRealPinTable.test_two_nets_cannot_take_the_same_pin` |
| **设计规则从文件读** | 不假设 8/8：从 `.epcb2` 的 `RULE/SAFE/safeClearance` 读间距、`trackWidth` 读线宽、`viaSize` 读过孔，只认 `ruleState=DEFAULT` 那份（`src/verify/rules.py`） | 四层样本文件里写的是**间距 6 mil、线宽 5/10 mil、过孔 Ø24**；我们再也不用拍一个「8/8」当规则。文件里没规则记录 → 返回空，调用方写「未采集」，不许当 0 | `tests.test_geom.TestRules.test_rules_come_from_the_project_file_not_from_our_assumption` |
| **自算几何复核** | 不靠客户端，按解析几何量不同网络、同层铜的**真实最小间距**：走线-走线 / 走线-焊盘 / 焊盘-焊盘 / 过孔相关，空间分桶选对（`src/verify/geom.py`） | 四层样本按本板规则 6 mil 量 13,925 对铜 → **16 处低于规则，最小 4.34 mil**（都在 0.5 mm QFP 出线口）；源板跟副本比差集 → **新增 0**；没 PCB / 没规则 / 没走线三种情况都报「未采集」+ 为什么 | `tests.test_geom.TestGeomCheck.test_it_measures_with_the_boards_own_clearance` |
| **活会话 DRC 跑不了要写出来** | `src/verify/review.py` 把活会话 `sch_Drc` 与自算几何两份**并列**；活会话起不来就记「未采集 + 原因」，不许留空表冒充 0 条 | 本机沙箱里 headless 会话起不来（`spawn EPERM`）：RUN.md 写「未采集 —— Failed to spawn the server copy」，同时明说「未采集不是没问题」；两份一致/不一致也分开写 | `tests.test_geom.TestBand.test_live_not_collected_is_written_down_not_left_blank` |
| **草稿图落 RUN 目录** | `write_artifacts` 把每条补得出的草稿画成 SVG 落 `drafts/<网络>.svg`，明细落 `drafts.json`，RUN.md 表里按规则列挂链接 | 「把 U1 换成 STM32G0B1CBT6」一次运行产出 **12 张 SVG**（8/8 的那些）+ `drafts.json` + `drc.json`，RUN.md 里点得开 | `tests.test_swap_pins.TestReconnectDrafts.test_drafts_land_in_the_run_dir_as_svg_with_links` |
| **频率 ≠ 型号** | 换型目标写成频率（`16MHz` / `8MHz`）→ 按「换时钟」判 HOLD，说清 PLL 分频 / 波特率 / 定时器时基 / 负载电容都要重算（同上） | 「把 Y1 换成 16MHz」以前回 NEED_INFO「换成哪个型号没写」—— 用户明明说清了规格，是我们的解析器只认型号 | `tests.test_agent.TestFourLayer.test_frequency_target_is_understood_as_frequency` |

**这一档的共同点**：输入全在工程文件里（网络、引脚、坐标、封装名），结论可以拿同样的数据复算一遍。

---

## 黄 · 粗判（会给结论，但明确标注「要你看一眼」）

| 判据 | 为什么只能粗判 | 工具怎么处理 | 钉住它的测试 |
|---|---|---|---|
| **晶振 / 复位脚按功能角色匹配** | 两边脚名不同（OSC_IN vs PF0-OSCIN），用途对上了，但外围取值（负载电容、RC）要不要跟着改，算不出来 | 判 HOLD，列出哪几个脚是功能匹配 | `tests.test_agent.TestFuncMatchPlan.test_func_match_when_name_differs` |
| **库外型号（`--assume-same-pinout`）** | 你断言脚位一一对应，工具不核验 | 判 HOLD，说清「未核验」 | `tests.test_agent.TestPipeline.test_unverified_target_downgrades_to_hold` |
| **引脚表来源不明** | 本机扫描 / 用户 CSV 来的引脚表，可能和实物有出入 | 判 HOLD，提示对数据手册 | `tests.test_agent.TestParts.test_assume_same_is_marked_unverified` |
| **内核差异** | 按型号系列前缀推断（GD32 → Cortex-M23），不是读数据手册 | 只作提醒条，不改硬件判定；整机判定因此降 HOLD | `tests.test_agent.TestDualVerdict.test_core_change_makes_system_hold` |
| **粗筛范围** | 只说「所有电容」「所有贴片」时，圈出来的范围没法核对 | 判 HOLD，说清混进了什么（比如晶振负载电容） | `tests.test_batch.TestSelector.test_kind_only_is_coarse` |
| **异形封装** | `USB-C-SMD_TYPE-C-16PIN` 这类只按「贴片 / 插件」粗判，具体脚型不判 | 不细判，按大类走；封装名读不出来按不匹配（宁可少圈） | `tests.test_batch.TestOddFootprint.test_usb_c_smd_counts_as_smd` |
| **去耦「就近」** | 距离按**焊盘最近边**算，但没有铜皮 / 电源平面 / 过孔信息：8 mm 之外的低感回路、平面割裂、回流路径全都算不出来 | 只数颗数，不判平面阻抗；焊盘解析不出来时退回器件中心（`basis: center`），连坐标都没有退回「同一条轨」（`by: rail`），理由里写明是哪一种 | `tests.test_batch.TestDecouplingPadBasis.test_same_layout_by_center_is_not_called_near`<br>`tests.test_batch.TestDecouplingRadius.test_without_pcb_coordinates_it_says_rail_not_distance` |
| **上拉电流** | 信号网上有按键到地时，按「按下才有电流」估，没算占空比 | 措辞写「按下时」，不写「静态功耗」 | `tests.test_edit.TestPullupCurrentWording.test_button_to_ground_makes_it_a_pressed_only_load` |
| **意图由模型补** | 正则认不出动作时，会问模型这句话想干什么；模型判错动词（把「删掉」当「查一下」）是可能的，它只是比你多认几种说法 | 默认关闭（`REFIT_LLM_INTENT=1` 才开）；只在 `action == unknown` 时问一次；输出必须过 schema（多写一个 `verdict` 就算不合格）；给的位号不在工程里 → **整句不采信**，回 NEED_INFO；判定字段压根不在 schema 里 | `tests.test_llm.TestAugment.test_a_designator_the_project_does_not_have_is_not_believed`<br>`tests.test_llm.TestTransportGuards.test_disabled_by_default` |
| **通用功能名词（I2C / SPI / UART / CAN）** | 工具认位号、网络名、型号，**不认协议名**。「把 I2C 上拉改了」里的 `I2C` 会被当成型号去查 → 筛 0 颗；板上真叫 `SDA1`/`SCL1` 的那组它看不见（但**看得见 `SDA1` 上的电阻是上拉**，见绿档「I2C 上拉」） | 筛 0 颗就直说「条件『I2C』筛出 0 颗」，**认不出时绝不退回按类型粗筛**（那会把全板电阻圈进来，一份 9 颗的清单点的却不是他说的 2 颗）；要改就按网络名说「把挂在 SDA1 上的电阻改成 3.3k」 | `tests.test_batch.TestSelector.test_a_protocol_name_finds_nothing_rather_than_everything` |

**这一档的共同点**：结论方向大概率对，但有一个变量在工程文件外面（数据手册、你的电路意图、铜皮）。

---

## 红 · 不做（明说，不假装能做）

| 不做 | 为什么 |
|---|---|
| **原地改原工程** | 写操作只发生在副本里。原工程改前改后哈希必须相同——这是"这次改动随时可以整份删掉"的唯一保证 |
| **换脚位的写回** | 脚位一挪，画在符号脚位上的引线就悬空；重画连线属于重新布图，不是换料。同脚位换料能写（见绿档）；异脚位**不写**，只给重映射计划、逐脚对照表，和板上要剪的那几段铜（见绿档「掉脚上的铜」），改线由人做 |
| **批量换型号** | 一批里每颗的引脚映射都要单独确认，错了看不出是哪一颗错的 |
| **一次动超过 40 颗** | 认知限制不是性能限制：表超过 40 行就不看了，不看就点确认等于没确认 |
| **PCB 布线 / 移动器件** | 副本上只删器件记录（COMPONENT / ATTR / PAD_NET），铜一格不动；重布只出草稿（`src/draft/router.py`，命令行壳在 `tools/draft-route.py`），落盘由人做 |
| **跨器件比较** | 「比 R1 大的」要全板值排序，目前只支持和常数比 |
| **多阶指代** | 承接只认上一句；三句连着说「这几颗」会接错 |
| **信号完整性 / 电源完整性 / 时序 / 热仿真** | 需要叠层参数、器件模型、实际负载，不在工程文件里 |
| **固件兼容性判断** | 只提醒内核差异；外设是否够用、时钟树能不能配，要人看手册 |

---

## 怎么用这张表

1. **看到 GO**：绿档那一列它是算过的，可以按清单落地；黄档里的东西它没算，自己过一眼。
2. **看到 HOLD**：先看理由落在黄档哪一条，那一条就是它不敢替你定的地方。
3. **看到 REFUSE**：绿档里的硬判据没过（封装 / 硬冲突 / 越界），改法本身不成立。
4. **想让它做红档里的事**：它不会做，也不会装作做了。
5. **怀疑某条判据变松了**：表里点那条测试，单独跑它 —— 绿档的每一条都能被一条测试当场证伪。

---

## 这张表自己怎么被验证

```
python -m unittest tests.test_coverage -v
```

`tests/test_coverage.py` 做五件事：

1. 绿档每一行必须至少有一个 `tests.xxx.TestYyy.test_zzz` —— 光写「有依据」不算数；
2. 表里出现的每一个测试 ID 都要能 import 到、能取到方法 —— 改名/删除立刻红；
3. 同一条测试不能被两行重复认领 —— 一条测试只许钉一个判据，否则删了它没人发现；
4. 黄档同样要钉测试（「只能粗判」也是要被证伪的说法），红档一律不许挂测试（挂了就是在装）；
5. 表里写的 `src/...py` 必须还在盘上，界面里那张表必须和本文同条目数、同测试 ——
   两份手抄的表只改一份，用户看到的就是另一份。

要说清的地方：**这就是「表不能比代码乐观」的全部机制。**
它证明不了判据是对的，只能证明「判据还没被悄悄改软、测试还在、说的文件还在」。
判据本身对不对，靠的是上表第二、三列和 `docs/known-limits.md` 里的边界说明。
