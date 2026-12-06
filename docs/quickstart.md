# 5 分钟上手

拿到这个项目，按顺序做四件事就够了。**不需要 EDA 客户端，不需要任何 API key。**

---

## ① 30 秒：看它到底能不能用

双击打开 [`dashboard.html`](../dashboard.html)。

**只看第一屏的「结论：现在能打样吗」**：

| 标记 | 含义 |
|---|---|
| ✔ 可以打样 | 原理图 + PCB + 铜全通，可以直接出图 |
| ◐ 原理图可改 | 原理图侧五类证据全过，但 PCB 侧没做（本案不涉及） |
| ✘ 暂不可改 | 有硬冲突，会说明卡在哪一条 |

下面的 43 个判项、证据图、能力边界，**等你想深究的时候再看**。

---

## ② 1 分钟：自己在命令行复现一遍

```bash
git clone https://github.com/1demon5/refit.git
cd refit
python -m src.demo
```

期望最后两行：

```
判项 43（未判 2）　失败 0　耗时 1.1s
总判定　PASS
```

**如果失败**，先看是哪一组红了：

- `离线直读` 红 → Python 版本或文件缺失
- `三件套自洽` 红 → `fixtures/` 里的工程被改过
- `判据基准校验` 红 → **判据本身坏了**（这一组专门管这个，见下）

> `未判 2` 是两项环境探测（`lceda-pro` 路径、工程目录），离线时不参与判定，不算失败。

---

## ③ 3 分钟：验证一个具体案例

以 **Case E（接口换代：Micro-USB → Type-C）** 为例，它是唯一走到「可以打样」的案例：

```bash
# 网表层面：原理图与 PCB 的器件、引脚、网络是否一致
python -m src.verify.triple fixtures/REFITCaseE/REFITCaseE.eprj3

# 板框：接口有没有贴到板边、要不要开孔
python -m src.verify.board fixtures/REFITCaseE/REFITCaseE.eprj3

# 坐标文件：每颗料是否都有确定位置
python -m src.report.place fixtures/REFITCaseE/REFITCaseE.eprj3

# 铜连通：走线真的把焊盘连起来了没有（网表对 ≠ 板子能用）
python -m src.verify.connectivity fixtures/REFITCaseE/REFITCaseE.eprj3
```

四条全 `PASS`，才算「可以打样」。

**想看图**：

```bash
python tools/view_export.py fixtures/REFITCaseE -o pcb.png --doc PCB --width 2200
```

不用开 800MB 客户端，1.6 秒出图。

---

## ④ 想用在自己的工程上

先确认你的工程能被离线读：

```bash
python -m src.ingest.esch <你的工程.eprj3>   # 原理图：器件 / 引脚 / 网络
python -m src.ingest.epcb <你的工程.eprj3>   # PCB：器件 / 焊盘 / 走线 / 板框
```

读得到，后面的判定才谈得上。读不到，说明格式有本项目没覆盖的情况 —— 提 issue 附上文件结构（**不要附整份工程，附一条记录即可**）。

**换芯的操作**需要 EDA 客户端（`docs/cli-notes.md` 里有接口说明），本项目只做**判定与自证**，不替你做设计决策。

---

## 三个最容易踩的坑

**① 板框是收尾动作，不是开工前提**

自动布线要求器件全在板框内，而接口要能插就得有一截在框外 —— 这两个要求天生冲突。
正确顺序：`布局 → 布线（板框临时放大）→ 收板框 / 开孔`。倒过来会直接卡死。

**② "应用成功" ≠ "已保存"**

标题栏的 `*` 号才是真相。我们实测过：布线 62 段记录 body 全空、文件大小没变，客户端却说"应用成功"。

**③ 网表对，不等于板子能用**

焊盘上标的网络名一致，只说明"逻辑上该这么连"；铜有没有真的连上、有没有短路，是另一层。
`src/verify/connectivity.py` 就是干这个的。

---

## 遇到问题看哪里

| 想知道 | 看 |
|---|---|
| 每条判据到底在验什么 | [`ACCEPTANCE.md`](../ACCEPTANCE.md) |
| 哪些事本项目做不到、为什么 | [`docs/known-limits.md`](known-limits.md) |
| CLI 接口有哪些坑 | [`docs/cli-notes.md`](cli-notes.md) |
| PCB 侧怎么读、怎么判 | [`docs/pcb-ingest.md`](pcb-ingest.md) |
| 某条结论是怎么得出来的 | [`DAILY-2026-12-06.md`](DAILY-2026-12-06.md) · [`DAILY-2026-12-07.md`](DAILY-2026-12-07.md) |
