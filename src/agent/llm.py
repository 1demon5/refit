"""模型只做一件事：把一句口语翻成 `intent.parse()` 认得的字段。

为什么只给它这一件事
    `compat/runs.md` 里有实测：同一道重映射题，DeepSeek / 通义 / 智谱三家独立厂商
    **都把 V33 搬到脚 36（PF7）**——按源器件脚号硬搬，没人去查目标器件该脚的真实功能。
    错的代价是不对称的：接错一个电源脚，人眼看不出，上电才炸。
    所以模型在这里**不碰任何电气事实**：判定、越界、约束账本、体检全由规则算。

三条硬约束
    1. 输出必须过 `SCHEMA`（手写校验，不引第三方依赖）。多一个字段也算不合格。
    2. 位号必须在工程里真实存在，否则整句退回 `NEED_INFO` —— 不猜。
    3. 任何异常 / 超时 / 验不过 → 返回 None，调用方**原样保留正则的结果**。

默认关闭
    只有 `REFIT_LLM_INTENT=1` 且配了 `REFIT_LLM_BASE` + `REFIT_LLM_KEY` 才启用。
    这样 48 判项与 273 条单测在不联网的机器上永远确定。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request

# 允许的字段与取值：与 intent.parse 的 action 词表对齐
ACTIONS = ("remove", "add", "swap", "query", "audit", "peripheral", "revalue", "unknown")

SCHEMA: dict = {
    "type": "object",
    "required": ["action"],
    "additionalProperties": False,
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "designators": {"type": "array", "items": {"type": "string", "pattern": r"^[A-Z]{1,3}\d{1,3}$"}},
        "target": {"type": "string"},
        "value": {"type": "string"},
        "kind": {"type": "string"},
        "confidence": {"type": "number"},
        "note": {"type": "string"},
    },
}

SYSTEM = (
    "你把一句中文 PCB 改版要求翻译成 JSON。只输出 JSON，不要解释，不要 Markdown。\n"
    "字段只允许这些，不许新增：\n"
    "  action        remove / add / swap / query / audit / peripheral / revalue / unknown\n"
    "  designators   文中出现的位号数组，形如 U3 C5 R12（只写原文有的，不要猜）\n"
    "  target        要换成的型号（只有 swap 才填）\n"
    "  value         要改成的值（只有 revalue 才填，如 1uF / 10k）\n"
    "  kind          器件大类（电阻/电容/芯片/连接器，可不填）\n"
    "  confidence    0~1，你对 action 的把握\n"
    "  note          一句话说明你为什么这么判（中文）\n"
    "禁止输出任何判定结论（GO/HOLD/REFUSE）、引脚映射、网络名 —— 那些不由你决定。\n"
    "如果这句话看不出要对哪颗器件做什么，action 写 unknown。"
)


class SchemaError(ValueError):
    """模型输出不合规。带上第一条原因，方便写进日志。"""


# ---------------------------------------------------------------- schema 校验
def validate(obj: object, schema: dict = SCHEMA, path: str = "$") -> list[str]:
    """够用的 JSON Schema 子集：type / required / enum / pattern / items / additionalProperties。"""
    errs: list[str] = []
    t = schema.get("type")
    if t == "object":
        if not isinstance(obj, dict):
            return [f"{path} 应该是对象，实际是 {type(obj).__name__}"]
        for k in schema.get("required") or []:
            if k not in obj:
                errs.append(f"{path} 缺必填字段 {k}")
        props = schema.get("properties") or {}
        if schema.get("additionalProperties") is False:
            for k in obj:
                if k not in props:
                    errs.append(f"{path} 不许出现字段 {k}")
        for k, v in obj.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
    elif t == "array":
        if not isinstance(obj, list):
            return [f"{path} 应该是数组，实际是 {type(obj).__name__}"]
        item = schema.get("items") or {}
        for i, v in enumerate(obj):
            errs += validate(v, item, f"{path}[{i}]")
    elif t == "string":
        if not isinstance(obj, str):
            return [f"{path} 应该是字符串，实际是 {type(obj).__name__}"]
    elif t == "number":
        if isinstance(obj, bool) or not isinstance(obj, (int, float)):
            return [f"{path} 应该是数字，实际是 {type(obj).__name__}"]
    if "enum" in schema and obj not in schema["enum"]:
        errs.append(f"{path} 不在枚举里：{schema['enum']}，实际 {obj!r}")
    if "pattern" in schema and isinstance(obj, str) and not re.fullmatch(schema["pattern"], obj):
        errs.append(f"{path} 不符合 {schema['pattern']}：{obj!r}")
    return errs


# ---------------------------------------------------------------- 传输
def enabled() -> bool:
    """默认关闭：要显式打开，避免"忘了有没有联网"这种不确定性。"""
    return (
        os.environ.get("REFIT_LLM_INTENT", "") == "1"
        and bool(os.environ.get("REFIT_LLM_BASE"))
        and bool(os.environ.get("REFIT_LLM_KEY"))
    )


def _endpoint() -> str:
    base = (os.environ.get("REFIT_LLM_BASE") or "").rstrip("/")
    return base + "/chat/completions" if not base.endswith("/chat/completions") else base


def _post(payload: dict, timeout: float = 20.0) -> dict:
    """OpenAI 兼容的 /chat/completions。密钥只在请求头里，不进日志。"""
    req = urllib.request.Request(
        _endpoint(),
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {os.environ.get('REFIT_LLM_KEY', '')}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _extract_json(text: str) -> str:
    """模型爱把 JSON 包在 ```json 里，或者前后加一句废话。取第一段花括号。"""
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.M)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise SchemaError("回包里没有 JSON")
    return s[i:j + 1]


def _ask(text: str, timeout: float = 20.0) -> str:
    body = {
        "model": os.environ.get("REFIT_LLM_MODEL") or "gpt-4o-mini",
        "temperature": 0,
        "max_tokens": 300,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": text},
        ],
    }
    res = _post(body, timeout=timeout)
    return (res.get("choices") or [{}])[0].get("message", {}).get("content", "")


# ---------------------------------------------------------------- 对外
def parse_intent(text: str, timeout: float = 20.0) -> tuple[dict | None, str]:
    """返回 (结果, 说明)。结果 None 表示「模型这条路没走通，请继续用正则」。

    说明是给日志/界面看的：`ok 1.2s` 或 `schema: $ 不许出现字段 verdict`。
    """
    if not enabled():
        return None, "未启用（REFIT_LLM_INTENT != 1）"
    t0 = time.time()
    try:
        raw = _ask(text, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return None, f"调用失败 {time.time() - t0:.1f}s：{type(e).__name__}: {e}"
    try:
        obj = json.loads(_extract_json(raw))
    except SchemaError as e:
        return None, f"回包取不出 JSON：{e}"
    except json.JSONDecodeError as e:
        return None, f"回包不是合法 JSON：{e}"
    errs = validate(obj)
    if errs:
        return None, "schema: " + errs[0]
    obj["_ms"] = int((time.time() - t0) * 1000)
    return obj, f"ok {time.time() - t0:.2f}s"
