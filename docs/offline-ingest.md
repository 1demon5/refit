# 离线直读：不启动客户端，直接解析 `.eprj3` 源文件

> 一句话：同样的数据，一条路要启动 800MB 的客户端，另一条路只是读文件。
> 实测两条路产出**逐引脚一致**，我们改走后者。

---

## 一、为什么改

原来的 L1 摄取层是这么干的：

```
启动 lceda-pro → open --headless → invoke 会话 → sch_Netlist.getNetlist()
→ 98KB JSON → build_graph() → design.graph.json
```

这条路走了两天，踩了 11 个「假成功」，其中至少 8 个不是电气问题，而是**隔着客户端取数据的副产物**：

| 坑 | 直接读文件时 |
|---|---|
| 工程树要轮询 30 秒才就绪 | 不存在 |
| 写完要 `waitForPersistReady` + `waitForAllDocsConsistent` | 不存在 |
| `add` 后立刻 `getGeometry` 坐标未稳定，线画错位置 | 不存在 |
| `addNetLabel` 返回 ok 但没附着到引脚 | 不存在 |
| 会话失效、多会话抢同一工程 | 不存在 |
| 改动只在内存，必须人工 Ctrl+S 才落盘 | 不存在 |

而工程目录里的 `eprj3-intro.md`（客户端自动生成）写得很清楚：

> `.eprj3` 拆成 **JSON 与纯文本文件的目录** —— **Git 友好，便于脚本和 AI 工具读写**，结构透明。

---

## 二、格式依据（全部官方，无逆向）

| 来源 | 性质 |
|---|---|
| 工程目录里的 `eprj3-intro.md` | 客户端创建工程时自动生成，说明文件夹结构与记录类型 |
| `lceda-pro doc format` | 客户端自带命令，输出 117.8 KB 格式 schema，描述原文「**可用于快速、直接生成工程文件**」 |
| `github.com/easyeda/easyeda-eprj3-format` | **官方账号**发布的格式说明仓库，含完整 example 工程 |
| `prodocs.lceda.cn/cn/format/` | 官方文档站（旧版 V2.2/V3 的 SQLite 格式） |

**明确不做的**：不逆客户端程序、不提取 AES 密钥、不解密官方加密块。
本次所有结论都来自「读自己工程的文件」+「跑官方命令」，每一行都能指回上面四条之一。

---

## 三、文件结构（实测）

```
BREATH555v10/
├── BREATH555v10.eprj3          3 KB   JSON 索引：name / profile（boards·schematics·sheets·pcbs）/ config
├── eprj3-intro.md              6 KB   官方格式说明（自动生成）
├── sch/Schematic1/
│   ├── P1.esch2              779 KB   页面源（内嵌符号与器件定义）
│   ├── P2.esch2               78 KB   空白页
│   └── Schematic1.ecfg       306 B    设计规则
├── pcb/PCB1.epcb2
└── panel/Panel1.epan2
```

### `.esch2` 是「多文档容器」

按 `DOCHEAD` 分段，BREATH555v10 的 P1 里有 46 个文档：

| docType | 数量 | 内容 |
|---|---|---|
| `SYMBOL` | 17 | 符号定义，**引脚在这里**（PIN 记录 + 引脚属性） |
| `DEVICE` | 17 | 器件定义，**供应商属性在这里**（立创号、封装名、电气参数） |
| `FOOTPRINT` | 10 | 封装定义 |
| `SCH_PAGE` | **1** | 真正的原理图页 |
| `BLOB` | 1 | 内嵌二进制（图框/图片） |

**这解释了体积差异**：P1 内嵌了它用到的全部符号与器件定义（自包含），所以 779 KB；P2/P3 是空白页，只有 78 KB。

### 每行格式

```
{"type":"COMPONENT","ticket":2,"id":"e1"}||{"partId":"TYPE-C_C9900012652.1","x":300,"y":600,...}|
```

`head.id` 是**图元唯一 ID**，`body` 才是内容。

---

## 四、数据链路（重建一个引脚的网络）

```
① SCH_PAGE 段的 COMPONENT
     head.id      = 图元 ID          389e73fb7912193f
     body.partId  = 器件引用         TYPE-C_C9900012652.1   ← 「型号_立创号.部件号」
     body.x/y/rotation/isMirror     放置位置与朝向

② 页面上引用的 ATTR（parentId = 图元 ID）
     Designator      → J1
     Unique ID       → gge1                    （与网表 internalId 一致）
     Footprint       → 封装 uuid

③ SYMBOL 段的 PIN（body.partId 与 ①的 partId **直接相等**）
     x/y             → 引脚连接点的相对坐标
     引用该 PIN id 的 ATTR → Pin Number / Pin Name

④ 绝对坐标 = 器件坐标 + 旋转后的引脚相对坐标

⑤ LINE（lineGroup = WIRE.id）→ 引线线段端点坐标
     端点落点与某个引脚绝对坐标重合 → 该引脚连到这条引线

⑥ ATTR key="NET"（parentId = WIRE.id）→ 网络名

⑦ DEVICE 段的 META.attributes → 立创号 / 封装名 / Value / Voltage Rating / Voltage - Supply …
```

### 一个必须记住的坑

**记录头的 `id` 只在单个文档内唯一，跨文档会重复。**

不同符号里的 PIN 都可能叫 `e1`。第一版用裸 id 做索引，后一个符号直接覆盖前一个的引脚属性，表现为：

- 电容两个引脚都显示「脚 2」
- LED 的引脚号变成 3（应为 2）
- 12 个引脚连不上网络

**修法**：所有 id 索引一律用 `(doc_uuid, id)` 作为键。这一条修完，八个工程全部零差异。

> 这个坑和之前 `nets_of` 折叠、`role_of` 判网络名是同一类错误：
> **同一套逻辑被套在语义不同的对象上**。id 的语义域是「文档」，不是「文件」。

---

## 五、对拍结果

### 八个工程，逐引脚

| 工程 | 器件 | 网络 | 引脚 | 与 CLI 网表 |
|---|---|---|---|---|
| REFITCaseA-base | 37 | 25 | 97 | **零差异** |
| REFITCaseB0 | 11 | 8 | 72 | **零差异** |
| REFITCaseB2 | 11 | 8 | 72 | **零差异** |
| REFITCaseC | 11 | 8 | 72 | **零差异** |
| REFITCaseD2 | 14 | 10 | 80 | **零差异** |
| REFITCaseE0 | 4 | 5 | 12 | **零差异** |
| REFITCaseE | 6 | 7 | 26 | **零差异** |
| REFITCaseF | 9 | 6 | 70 | **零差异** |

对拍口径：**有网络的引脚逐个比网络名**，同时检查「仅参照有」「仅本次有」「网络名不符」三项，任一非空即 FAIL。

### 器件属性（37 器件 × 12 字段）

`manufacturerPart` / `supplierPart` / `footprintName` / `supplierFootprint` / `pinCount` /
`value` / `voltageRating` / `voltageSupply` / `powerWatts` / `manufacturer` /
`addIntoBom` / `convertToPcb`

**不一致：0 处。** 这四项直接决定体检层能不能跑（耐压降额要看 `voltageRating`，供电越界要看 `voltageSupply`）。

### 一键复跑

```bash
python -m src.demo                        # 含「离线直读」段，8 个工程逐引脚对拍
python -m src.ingest.esch <工程.eprj3> --compare <design.graph.json>
```

---

## 六、两条路的对比

| 维度 | CLI 导网表 | 离线直读 |
|---|---|---|
| 前置条件 | 装 800 MB 客户端、保持运行、开会话 | 有工程目录即可 |
| 单次耗时 | 20–40 秒（含会话建立与轮询） | **0.05 秒** |
| 依赖 | 客户端版本、会话状态、工程树就绪 | 无 |
| 失败模式 | 11 种「假成功」，都要三角验证 | 解析失败会抛异常，不会静默 |
| 与 Git 协作 | 无法 diff | 源文件是文本，**天然可 diff** |
| 评委复现 | 必须装客户端 | 拿到工程就能跑 |

**保留 CLI 路线**：`--live` 模式仍从客户端导网表，用于交叉验证。两条独立路径给出同一结论，比一条路径自证更有说服力。

---

## 七、边界（不藏）

- **只处理单工程内多页**，跨工程引用（`source` 指向共享库）未验证。当前 12 个测试工程都是自包含的。
- **非直角旋转会直接报错**，不静默算错。实测 12 个工程的器件旋转全是 0，90/180/270 有代码但未被真实数据覆盖。
- **`mirror`（镜像）** 按「先 X 镜像再旋转」处理，同样未被真实数据覆盖。
- **PCB（`.epcb2`）尚未验证**——格式同样是逐行 JSON，但本模块只做原理图。
- **网络合并靠坐标重合**，容差 0.6。若手绘引线端点有偏差（未吸附），会漏连。EDA 正常保存的数据都是吸附的。

---

## 八、对项目的影响

1. **L1 摄取层不再依赖客户端**：`load_design()` 门面，给 `.eprj3` 走文件直读，给网表 JSON 走 `build_graph`，下游（体检 / 约束 / ECO / 校验）一行未改。
2. **`docs/known-limits.md` 里那 11 个假成功**，现在有了对照解释：它们不是 EDA 的问题，是**取数路径的问题**。这份对照已写入本文第五节与第六节。
3. **写入路径的下一步**：既然读能直接读源文件，写也应该「生成源记录 + `lceda-pro format validate` 校验」，而不是 `add`/`addNetLabel` 层层调 API。`format validate` 在 `docs/cli-notes.md` 里记过但一直没用起来。
