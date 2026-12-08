"""离线直读：电源符号（GND / 3V3 / 5V）必须算进连通性。

这不是「多识别一种图元」的小事，而是一个会**静默产出假结论**的坑：

    官方四层板上，电容画成「引脚出来接一个 GND 符号」，那段引线本身没有 NET 属性
    （实测 value 为空串）。只认 NET 属性的解析器，会把整块板上 14 颗电容判成
    「两个脚都没接网络」，于是：

        改值 →「不影响电路」（碰巧对）
        删除 →「本来就没接任何网络，删掉不影响任何连接」（错，而且是危险的那种错）

这条测试就钉住这件事：全板电容至少有一端有网络，且解析问题为 0。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.ingest.esch import load_design  # noqa: E402

SAMPLE = ROOT / "samples/official-4layer/board/rev3-4layer"
import os as _os
HAVE_SAMPLES = _os.path.isdir(SAMPLE)


@unittest.skipUnless(HAVE_SAMPLES, "samples/ 样本工程未取，见 tools/fetch-4layer-sample.sh")
class TestPortNets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = load_design(SAMPLE)

    def test_no_capacitor_is_orphaned(self):
        pins = self.g["pins"]
        caps = [d for d, c in self.g["components"].items() if d.startswith("C")]
        self.assertGreater(len(caps), 10, "样本板上的电容应当不止十颗")
        bad = [d for d in caps
               if not any(p["net"] for p in pins.values() if p["designator"] == d)]
        self.assertEqual(bad, [], f"这些电容仍被判成无网络：{bad}")

    def test_cap_sits_between_rail_and_ground(self):
        pins = self.g["pins"]
        nets = {p["net"] for p in pins.values() if p["designator"] == "C2" and p["net"]}
        self.assertEqual(nets, {"5V", "GND"})

    def test_ports_do_not_create_phantom_problems(self):
        # 端口只补网络名，不该制造「一脚多网」这类噪声；有的话说明并簇判据松了
        self.assertEqual(self.g["problems"], [])

    def test_net_count_is_stable(self):
        # 端口只是给已有网络补名字，不该凭空造出新网络
        s = self.g["stats"]
        self.assertEqual(s["netCount"], 74)
        self.assertEqual(s["pinCount"], 717)

    def test_unconnected_pins_are_real_opens(self):
        # 剩下的未连接脚必须是真的 NC / 没用到的 GPIO，不能是「解析漏了」
        loose = [k for k, v in self.g["pins"].items() if not v["net"]]
        self.assertLess(len(loose), 30, f"未连接引脚偏多，疑似又漏解析：{loose[:10]}")
        for k in loose:
            p = self.g["pins"][k]
            self.assertTrue(p.get("pinName") is not None)


if __name__ == "__main__":
    unittest.main()
