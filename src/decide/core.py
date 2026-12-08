"""芯片内核/厂商的粗略识别。

只服务一件事：换芯时提醒 **脚位兼容 ≠ 固件能跑**。
这是硬件改版里最容易漏掉的一环 —— 工程师看引脚表对上了就以为能上，
结果固件里全是另一套寄存器。

这不是精确判定。判据只有「型号前缀」这一条公开常识，所以：
- 只能答出系列级别，答不出具体型号差异
- 查不到就返回 None，**不猜**
"""

from __future__ import annotations

# 前缀从长到短匹配，避免 GD32F4 吃掉 GD32F450 这类更细的前缀
FAMILIES: list[tuple[str, str, str]] = [
    # 兆易创新 GD
    ("GD32F10", "Cortex-M3", "兆易 GD"),
    ("GD32F20", "Cortex-M3", "兆易 GD"),
    ("GD32F30", "Cortex-M4", "兆易 GD"),
    ("GD32F35", "Cortex-M4", "兆易 GD"),
    ("GD32F40", "Cortex-M4", "兆易 GD"),
    ("GD32F45", "Cortex-M4", "兆易 GD"),
    ("GD32F50", "Cortex-M33", "兆易 GD"),
    ("GD32E10", "Cortex-M4", "兆易 GD"),
    ("GD32E23", "Cortex-M23", "兆易 GD"),
    ("GD32E50", "Cortex-M33", "兆易 GD"),
    ("GD32VF", "RISC-V", "兆易 GD"),
    ("GD32W5", "Cortex-M33", "兆易 GD"),
    # 意法 ST
    ("STM32F0", "Cortex-M0", "ST"),
    ("STM32F1", "Cortex-M3", "ST"),
    ("STM32F2", "Cortex-M3", "ST"),
    ("STM32F3", "Cortex-M4F", "ST"),
    ("STM32F4", "Cortex-M4F", "ST"),
    ("STM32F7", "Cortex-M7", "ST"),
    ("STM32G0", "Cortex-M0+", "ST"),
    ("STM32G4", "Cortex-M4F", "ST"),
    ("STM32H5", "Cortex-M33", "ST"),
    ("STM32H7", "Cortex-M7", "ST"),
    ("STM32L0", "Cortex-M0+", "ST"),
    ("STM32L1", "Cortex-M3", "ST"),
    ("STM32L4", "Cortex-M4F", "ST"),
    ("STM32L5", "Cortex-M33", "ST"),
    ("STM32U5", "Cortex-M33", "ST"),
    ("STM8", "STM8 专用内核", "ST"),
    # 沁恒 WCH
    ("CH32V", "RISC-V", "沁恒 WCH"),
    ("CH32X", "RISC-V", "沁恒 WCH"),
    ("CH32L", "RISC-V", "沁恒 WCH"),
    ("CH32F0", "Cortex-M0", "沁恒 WCH"),
    ("CH32F1", "Cortex-M3", "沁恒 WCH"),
    ("CH32F2", "Cortex-M4F", "沁恒 WCH"),
    ("CH5", "Cortex-M0", "沁恒 WCH"),
    ("CH6", "Cortex-M0", "沁恒 WCH"),
    # 极海 APEXMIC
    ("APM32F00", "Cortex-M0+", "极海 APEXMIC"),
    ("APM32F0", "Cortex-M0", "极海 APEXMIC"),
    ("APM32F1", "Cortex-M3", "极海 APEXMIC"),
    ("APM32F4", "Cortex-M4F", "极海 APEXMIC"),
    # 航顺 HK
    ("HK32F0", "Cortex-M0", "航顺 HK"),
    ("HK32F1", "Cortex-M3", "航顺 HK"),
    ("HK32F3", "Cortex-M4", "航顺 HK"),
    ("HK32F4", "Cortex-M4F", "航顺 HK"),
    # 雅特力 AT
    ("AT32F4", "Cortex-M4F", "雅特力 AT"),
    ("AT32F01", "Cortex-M0+", "雅特力 AT"),
    ("AT32F02", "Cortex-M0+", "雅特力 AT"),
    # 灵动 MM
    ("MM32F0", "Cortex-M0", "灵动 MindMotion"),
    ("MM32F1", "Cortex-M3", "灵动 MindMotion"),
    ("MM32F3", "Cortex-M3", "灵动 MindMotion"),
    ("MM32L0", "Cortex-M0", "灵动 MindMotion"),
    ("MM32SPIN", "Cortex-M0", "灵动 MindMotion"),
    # 国民技术 N
    ("N32G0", "Cortex-M0", "国民技术 Nations"),
    ("N32G4", "Cortex-M4F", "国民技术 Nations"),
    ("N32G43", "Cortex-M4F", "国民技术 Nations"),
    ("N32G45", "Cortex-M4F", "国民技术 Nations"),
    # 其他常见
    ("RP2040", "Cortex-M0+ 双核", "树莓派"),
    ("ESP32", "Xtensa", "乐鑫 Espressif"),
    ("ESP8266", "Xtensa", "乐鑫 Espressif"),
    ("ATMEGA", "AVR", "Microchip"),
    ("ATMEGA3", "AVR", "Microchip"),
    ("PIC16", "PIC", "Microchip"),
]


def core_of(name: str) -> dict | None:
    """型号 → {core, vendor, family}。查不到返回 None（不猜）。"""
    if not name:
        return None
    key = "".join(str(name).split()).upper()
    best: tuple[str, str, str] | None = None
    for prefix, core, vendor in FAMILIES:
        if key.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, core, vendor)
    if not best:
        return None
    return {"core": best[1], "vendor": best[2], "family": best[0], "name": name}


def compare(src: str, tgt: str) -> dict:
    """两颗芯片的内核关系：same / same-vendor / different / unknown。

    措辞克制：这只是「按型号系列推断」，最终以数据手册为准。
    """
    a, b = core_of(src), core_of(tgt)
    if not a or not b:
        return {"status": "unknown", "from": a, "to": b,
                "note": "型号系列不在识别表里，内核差异需要你自己核对数据手册"}
    if a["core"] != b["core"]:
        return {"status": "different", "from": a, "to": b,
                "note": (f"内核不同：{a['core']}（{a['vendor']}）→ {b['core']}（{b['vendor']}）。"
                         "脚位可以兼容，但固件是另一套指令集与外设，必须重写移植")}
    if a["vendor"] != b["vendor"]:
        return {"status": "same-vendor", "from": a, "to": b,
                "note": (f"内核相同（{a['core']}），厂商不同（{a['vendor']} → {b['vendor']}）。"
                         "启动文件、时钟树、外设寄存器地址要逐项核对，固件不能直接烧")}
    return {"status": "same", "from": a, "to": b,
            "note": f"同厂商同内核系列（{a['vendor']} {a['core']}），固件移植量最小"}


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="型号 → 内核（按系列前缀推断）")
    ap.add_argument("names", nargs="+")
    a = ap.parse_args(argv)
    for n in a.names:
        c = core_of(n)
        print(f"{n:<24} {c['core'] + '　' + c['vendor'] if c else '不认识（不猜）'}")
    if len(a.names) >= 2:
        r = compare(a.names[0], a.names[1])
        print(f"\n{a.names[0]} → {a.names[1]}")
        print(f"  {r['status']}：{r['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
