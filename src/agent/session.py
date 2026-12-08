"""会话状态：让「这几颗」「刚才那批」有落点。

单句解析是纯函数，看不到上一句。可真用起来，工程师一定是接着说的：

    把 100nF 的电容都改成 1uF
    这几颗再加上 C10
    这几颗都换成 2.2uF

以前第二句会回「我这里是单句独立解析，请直接报位号」——技术上诚实，用起来很蠢：
他刚看着那 9 颗的高亮，凭什么要再抄一遍位号。

## 三条刻意的取舍

1. **只记结果，不记过程。** 记的是「上一句圈到哪几颗、做了什么、成没成」，
   不是推理链。承接时要把这 9 颗重新摆到台面上，他才能核对「接的是不是他想的那个」。

2. **承接来的范围照样过漏斗。** 不直接塞给下游，而是当成一句新的「显式位号」条件
   再走一遍 selector。这样界面和报告上仍然能看到「这几颗 = 哪 9 颗」，
   不会变成一个黑箱集合 —— 圈错范围是批量唯一的致命错误，承接不能绕过核对。

3. **没改成的、删掉的，不当作可承接的批次。** NEED_INFO / REFUSE 的范围如果被
   「这几颗」接走，等于把一次没通过的推演当成既成事实；删掉的器件已经不在板上，
   再去承接只会得到「位号不存在」。
"""

from __future__ import annotations

import re

# 「再加上」「去掉」—— 相对上一批的增删。这两个词决定承接是取并集还是做差集。
RE_MORE = re.compile(r"(?:再|另外|顺便)?\s*(?:加上|加进|再加|增加|补上|添上|追加)")
RE_DROP = re.compile(r"去掉|拿掉|移除|剔除|不要|排除")

# 能承接的结论：改成了，或者改成但要人确认。其余都不承接。
CARRYABLE = ("GO", "HOLD")
# 这些动作的结果不承接：删掉的不在板上了，新增的还没进工程。
NO_CARRY = ("remove", "add")


def _des_key(d: str) -> tuple:
    m = re.match(r"^([A-Za-z_]+)(\d+)$", d or "")
    return (m.group(1), int(m.group(2))) if m else (d or "", 0)


class Session:
    """一个用户对一块板的一段对话。多块板各用各的，不要混。"""

    def __init__(self, limit: int = 20):
        self.turns: list[dict] = []
        self.limit = limit

    # ---- 记 ----
    def remember(self, run) -> None:
        """把这一轮的**结果**记下来。只记能承接的。"""
        it = run.ctx.get("intent") or {}
        action = it.get("action") or ""
        edit = run.ctx.get("edit") or {}
        scope = run.ctx.get("scope") or {}

        targets = list(edit.get("designators") or [])
        if not targets:
            targets = list(scope.get("targets") or [])

        # 粗筛圈出来的一批（只按类型 / 「所有」）不能承接。
        # 它之所以停在 HOLD，就是要人逐颗核过；「这几颗」接过去再改，
        # 等于把一次没核过的范围洗成显式位号，下一句就顺理成章判 GO 了。
        if scope.get("coarse"):
            self._push({"text": run.text, "action": action, "targets": [],
                        "count": len(targets), "gone": False, "coarse": True,
                        "verdict": run.verdict, "carry": False})
            return

        if action in NO_CARRY or not targets or run.verdict not in CARRYABLE:
            # 仍然留一条痕（不参与承接），这样「上一句是什么」在报告里对得上。
            # 删除要额外标 gone：这批器件已经不在板上了，后面的「这几颗」不能再接过去，
            # 也不能往前穿透到更早那批 —— 那是另一批，接错了就是静默改成别的器件。
            self._push({"text": run.text, "action": action, "targets": [],
                        "count": len(targets), "gone": action == "remove",
                        "verdict": run.verdict, "carry": False})
            return
        self._push({"text": run.text, "action": action, "targets": targets,
                    "verdict": run.verdict, "carry": True,
                    "what": edit.get("op") or action})

    def _push(self, turn: dict) -> None:
        self.turns.append(turn)
        if len(self.turns) > self.limit:
            self.turns = self.turns[-self.limit:]

    # ---- 取 ----
    def last(self) -> dict | None:
        return self.turns[-1] if self.turns else None

    def last_carry(self) -> dict | None:
        """最近一批能接的。遇到「删掉的那批」就停 —— 不能往前穿透到更早的另一批。"""
        for t in reversed(self.turns):
            if t.get("gone") or t.get("coarse"):
                return None
            if t.get("carry") and t.get("targets"):
                return t
        return None

    # ---- 用 ----
    def apply(self, it: dict, text: str) -> dict | None:
        """句子里出现指代（这几颗 / 刚才那批）时，把上一批接上。

        返回承接说明（给上下文和界面用）；接不上返回 None，此时保持 intent 原本的追问。
        """
        if not it.get("anaphora"):
            return None
        if not it.get("action") or it.get("action") == "unknown":
            # 「这几颗再加上 C10」——范围接上了，但没说要干什么。这时候替它猜动词
            # 等于替他决定改还是删，宁可继续问「要做什么」。
            return None
        prev = self.last_carry()
        if not prev:
            last = self.last()
            if last and last.get("coarse"):
                return {"mode": "coarse", "text": last.get("text") or "",
                        "count": last.get("count") or 0, "targets": [],
                        "named": [], "dropped": [], "notInPrev": []}
            if last and last.get("gone"):
                # 这不是「接不上」，是「接的东西已经没了」——必须说出来，
                # 否则他会以为我在改刚删掉的那批，其实我什么都没改。
                return {"mode": "gone", "text": last.get("text") or "",
                        "count": last.get("count") or 0, "targets": [],
                        "named": [], "dropped": [], "notInPrev": []}
            return None

        named = [d for d in (it.get("designators") or []) if d]
        excl = [d for d in (it.get("exclude") or []) if d]
        base = list(prev["targets"])
        drop = bool(RE_DROP.search(text or ""))

        if drop or excl:
            out = [d for d in base if d not in set(named) | set(excl)]
            # 「这几颗去掉 C3」如果 C3 本来就不在这一批里，要说出来，不能默默没事发生
            notin = [d for d in named + excl if d not in base]
            mode = "drop"
        else:
            out = base + [d for d in named if d not in base]
            notin = []
            mode = "add" if named else "same"

        note = {
            "text": prev.get("text") or "",
            "action": prev.get("action") or "",
            "count": len(prev["targets"]),
            "mode": mode,
            "named": named,
            "dropped": excl or (named if drop else []),
            "notInPrev": notin,
            "targets": sorted(dict.fromkeys(out), key=_des_key),
        }
        if not note["targets"]:
            # 一整批被「去掉」光了：这不是可执行的一句，直接告诉他
            return note

        # 覆盖意图：显式位号 + 批量。原本因为「指代说不清」被判 ok=False 的，现在补齐了。
        it["designators"] = note["targets"]
        it["designator"] = note["targets"][0] if len(note["targets"]) == 1 else None
        it["batch"] = len(note["targets"]) > 1
        it["ok"] = True
        it["missing"] = []
        it["hint"] = ""
        scope = it.setdefault("scope", {})
        scope["designators"] = note["targets"]
        scope["carried"] = {"text": note["text"], "count": note["count"]}
        if len(note["targets"]) == 1:
            scope["range"] = None
        return note

    def reset(self) -> None:
        self.turns = []

    def digest(self) -> dict:
        """给界面用的一小份状态：第几句、上一批是什么、能不能承接。"""
        prev = self.last_carry()
        return {
            "turn": len(self.turns),
            "last": ({"text": prev.get("text") or "", "count": len(prev["targets"]),
                      "targets": list(prev["targets"])} if prev else None),
        }
