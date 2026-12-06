# 测试素材登记

> 存放可**直接跑通判定**的 `.eprj3` 工程。每个素材须登记来历、许可、器件数与用途。

| 目录 | 来历 | 许可 | 器件 | 内容 | 用途 |
|---|---|---|---|---|---|
| `REFITCaseE/` | 本项目自建（Case E 接口换代，Micro-USB → Type-C-16P） | MIT（随本仓库） | 6（C1 / D1 / J1 / R3 / R4 / R5） | 原理图 P1 + **已导入的 PCB1**（66 焊盘 / 7 网络 / 未布线） | A3 · A6 |

## 为什么要把它放进仓库

`REFITCaseE` 是**第一个随仓库一起交付的完整工程**，选它是因为它同时满足三件事：

1. **有真实 PCB** —— `.epcb2` 里 6 个器件、66 个焊盘、7 条网络，不是空壳；
2. **是换版之后的产物** —— J1 已经换成 Type-C-16P，R4/R5 两颗 5.1k CC 下拉在位；
3. **体积小** —— 466 KB，6 个文件，评委 clone 下来立刻能跑。

于是评委不需要本机的 `projects` 目录，也能直接：

```bash
python -m src.verify.triple fixtures/REFITCaseE/REFITCaseE.eprj3   # A6 四项判定
python tools/view_export.py fixtures/REFITCaseE -o pcb.png --doc PCB # 渲染出图
```

或者把 `fixtures/REFITCaseE/` 整个拖进 [easyeda-viewer 在线版](https://easyeda.github.io/easyeda-viewer/) 自己看。

## 这一份能证明什么、不能证明什么

| 能 | 不能 |
|---|---|
| 原理图与 PCB 的器件集合、Unique ID、逐脚网络完全一致（24 脚 == 24 焊盘） | 板框与开孔——导入 PCB **不会**自动生成板框，这一步要在编辑器里手工画 |
| J1 的 16 个焊盘（`A1B12/A4B9/A5/A6/A7/A8/B1A12/B4A9/B5/B6/B7/B8` + 固定脚 `1`–`4`）与符号逐脚对得上 | 布局布线——当前只有飞线，没有任何走线与过孔 |

> 素材是自建工程而非公开开源项目，因此按 MIT 随本仓库分发，不涉及第三方授权。
