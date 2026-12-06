# tools

**根目录只放"现在还在用"的脚本。** 历史的一次性调试脚本全部归档在 [`_legacy/`](_legacy/)。

## 根目录

| 脚本 | 作用 | 依赖 |
|---|---|---|
| `view_export.py` | 用官方 `easyeda-viewer` 离屏渲染 `.eprj3` → PNG，不开客户端 | Python 标准库 + Edge/Chrome |
| `make_casea_figure.py` | 拼 Case A 的换芯前后对比图，顺带算像素差异 | Pillow + numpy |
| `make_defect_set.py` | 生成体检用的 12 个注入缺陷样本 | Python 标准库 |
| `gh_push.py` | 通过 GitHub API 推送，带 `.gh_last_pushed` 记忆点 | Python 标准库 |
| `build-caseb.js` | Case B 夹具构建（在 EDA 客户端会话里跑） | `lceda-pro` CLI |
| `build-caseE.js` | Case E 夹具构建（Micro-USB → Type-C） | `lceda-pro` CLI |
| `probe-esch2.py` | `.esch2` 格式探针，用于定位记录结构 | Python 标准库 |

前四个是交付物的一部分；后三个是**构建证据时用的工具**，普通验收不需要跑。

## `_legacy/` 是什么

90 个早期脚本：`probe-*.js`（CLI 接口探测）、`create-project*.js`（建工程试错）、
`fix-*.js`（连线修正）、`build-v2..v11.js`（呼吸灯板的逐版构建）。

它们记录了**CLI 到底能做到什么、坑在哪**——`docs/cli-notes.md` 和 `docs/known-limits.md`
的结论都出自这些脚本的实测。所以不删，但也不该摆在根目录让人误以为是主流程。

需要追溯某条结论是怎么得出来的，来这里找。

> 注意：这些脚本依赖 `lceda-pro` 客户端会话，**不能独立运行**，也不在自检链路上。
> 跑验收请用 `python -m src.demo`，与它们无关。
