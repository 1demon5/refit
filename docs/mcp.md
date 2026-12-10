# MCP 服务：把 REFIT 挂进任何 Agent

> 一句话：**6 个只读工具**，宿主（Claude / WorkBuddy / 任何支持 MCP 的客户端）拿去就能用。
> 没有一个是写操作 —— 与项目主张一致：写接口实测不可靠，落地由人执行。

```bash
python -m src.mcp          # stdio，一行一个 JSON-RPC
python -m unittest tests.test_mcp -q   # 13 条测试：协议、只读、错输入
```

零依赖：协议自己实现（initialize / tools/list / tools/call），只用标准库。

---

## 一、挂载配置

宿主配置里加一段（路径换成你自己的仓库位置）：

```json
{
  "mcpServers": {
    "refit": {
      "command": "python",
      "args": ["-m", "src.mcp"],
      "cwd": "D:/refit"
    }
  }
}
```

`cwd` 必须是仓库根目录（`src/` 在它下面）；不写 `cwd` 时 `-m src.mcp` 找不到模块。

---

## 二、六个工具

| 工具 | 参数 | 返回什么 | 什么时候用 |
|---|---|---|---|
| `refit_run` | `sentence` + `project`（+ `session: true` 承接上一句） | 判定 `GO/HOLD/REFUSE/NEED_INFO`、理由、逐阶段结论、「需要你动手」清单 | 想问「这句话改了会怎样」 |
| `refit_health` | `project` | `error` / `warn` 计数 + 逐条明细（规则、位号、网络、依据、建议） | 只想体检，不改任何东西 |
| `refit_query` | `project` + `name`（位号或网络名） | 器件的值/封装/每个脚接哪条网；或一条网络的成员 | 想核一个事实，不要结论 |
| `refit_capabilities` | — | 判据覆盖地图三档（绿/黄/红）条目 + 四种判定的含义 | 回答「你凭什么下这个结论」 |
| `refit_list_cases` | 可选 `dir` | 已预演的用例（一句话 + 判定） | 线上展示页或快速试跑 |
| `refit_explain` | `verdict` | 这种判定什么意思、什么时候出现、怎么处理 | 不需要工程也能问 |

### 一次调用的样子

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call",
 "params":{"name":"refit_run",
           "arguments":{"sentence":"删除 C5","project":"samples/official-4layer/board/rev3-4layer"}}}
```

回的是 MCP 标准的 `content[0].text`，里面是一段 JSON 文本：

```json
{
  "verdict": "HOLD",
  "verdictText": "建议先看一眼　计划成立，但出现了需要人判断的变化",
  "why": ["C5（1uF）是 U4.1（VIN）、U4.3（CE）、U3.28（VDD）的「就近」高频去耦。删掉后，这颗芯片电源脚 8 mm 内一颗高频去耦都不剩（最近的同类电容在 9.1 mm 外）…"],
  "manual": [{"title": "在 EDA 里删除器件", "detail": "原理图删掉 C5，同步到 PCB…"}],
  "readonly": true
}
```

`why` 是给人看的理由，`manual` 是给人做的动作 —— **工具自己不落地**。

---

## 三、只读怎么证明

不是嘴上说。`tests/test_mcp.py` 里有一条真去数：

```
test_run_returns_a_verdict_and_writes_nothing
  跑前：工程目录下每个文件的 (字节数, mtime) 快照
  跑一次 refit_run
  跑后：逐个比对 —— 必须一模一样
```

另外两条：

- 所有工具返回都带 `"readonly": true`，宿主能看到这个字段
- 工程路径不存在 → `isError: true` + 「工程不存在：…」，不抛栈

---

## 四、错误处理约定

| 情况 | 返回 |
|---|---|
| 方法不存在 | JSON-RPC `-32601` |
| 发来的一行不是 JSON | `-32700`（不退出进程） |
| 工具名不存在 | `-32602` |
| 参数问题（空句子、工程不存在、位号查不到） | `result.isError = true` + 一句中文原因 |
| 内部异常 | `result.isError = true` + 「内部错误：…」 |

**通知（没有 `id` 的消息）一律不回** —— 这是 MCP 的规矩，回了会被宿主当成脏数据。

---

## 五、不做什么

- 不提供写工程、改网表、导 BOM 的工具（`importChanges` 返回 true 却零变更，实测不可靠）
- 不代理 LLM：这一层没有任何模型调用，判定全由规则算
- 不联网：只在传入的 `project` 路径下读文件

---

## 六、和 EDA 客户端 MCP 的关系

嘉立创 EDA 专业版客户端自带 `--mcp stdio|http`（见 [`cli-notes.md`](cli-notes.md)），
那是**它把工程能力暴露出来**；这里是**REFIT 把判断能力暴露出来**。
两者可以同时挂在一个宿主上：客户端负责读改工程，REFIT 负责「这么改行不行、改完坏没坏」。
