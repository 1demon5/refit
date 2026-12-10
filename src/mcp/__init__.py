"""轻量 MCP（Model Context Protocol）服务：把 REFIT 的只读能力挂给别的 Agent。

为什么是「只读」
    这个工具的主张是「不改工程一个字节」——写接口实测不可靠（`importChanges` 返回
    true 却零变更）。所以 MCP 这一层只放出**能复算的查询**：跑推演、查体检、查器件、
    查能力边界。没有任何一个工具会写盘。

为什么手写 JSON-RPC 而不是装 SDK
    项目立了个规矩：核心模块只用标准库。MCP 的 stdio 传输就是「一行一个 JSON」，
    initialize / tools/list / tools/call 三个方法足够挂进任何宿主。

用法
    python -m src.mcp              # 从 stdin 读 JSON-RPC，往 stdout 写回
"""
