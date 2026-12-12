"""写回副本（src/emit）的钉子。

这一层的承诺只有一句：**除预期改动外零差异**。所以每个测试都在钉同一个问题——
改完之后，能不能证明"只有该改的那几行动了"。四条证据缺一条都算失败：

    1. 原工程哈希不变（不是"我没动它"，是"算给你看"）
    2. 文件级：消失/新增的每一行都在计划内
    3. 语义级：副本读回来 == 管线里的沙盘推演
    4. PCB 侧：器件数与计划一致

钉住的几个真坑（都是开发时踩出来的）：
    · Value 存在**器件定义**上，不是实例上 → 改一颗 100nF 会把共用定义的 9 颗一起改
    · 批量改值时"只被自己用"的判断会漂移 → 最后一颗就地改，把原定义改没了
    · 删器件不能删引线与走线 → 那属于页面与板，不归器件
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.agent import pipeline
from src.emit import audit, project, records, writeback
from src.ingest.esch import load_design

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"
SCH = FOUR / "sch" / "Schematic1" / "P1.esch2"
PCB = FOUR / "pcb" / "PCB1.epcb2"


class _FakeRun:
    """只喂给"该不该写"的那几道闸门用，不跑管线。"""

    def __init__(self, verdict: str, edit: dict, project_path: Path | str = FOUR):
        self.verdict = verdict
        self.system_verdict = verdict
        self.project = Path(project_path)
        self.ctx = {"edit": edit, "graph": {}}


class TestRecords(unittest.TestCase):
    """记录级改法：定点替换，不重排整行。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="refit-rec-"))
        self.sch = self.tmp / "P1.esch2"
        shutil.copy2(SCH, self.sch)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_clone_leaves_the_original_definition_alone(self):
        lines = records.read_lines(self.sch)
        users = records.device_users(lines)
        dev = next(u for u, ds in users.items() if len(ds) >= 3)
        before = records.device_attrs(lines, dev)
        n_before = len(lines)

        records.clone_device(self.sch and lines, dev, "1uF", "deadbeefdeadbeef")
        after = records.device_attrs(lines, dev)

        # 原定义一个字都没改：共用它的那些位号还在用它
        self.assertEqual(after, before)
        self.assertEqual(len(lines), n_before + 2, "一份器件定义应该是 DOCHEAD + META 两行")
        new = records.device_attrs(lines, "deadbeefdeadbeef")
        self.assertEqual(new["Value"], "1uF")
        # 旧料的采购字段必须清掉，否则 BOM 会照着旧料号下单
        self.assertEqual(new["Supplier Part"], "")
        self.assertEqual(new["Manufacturer Part"], "")

    def test_set_value_keeps_the_rest_of_the_line_byte_identical(self):
        lines = records.read_lines(self.sch)
        cid = records.find_component(lines, "C13")
        idx = next(r.index for r in records.iter_records(lines)
                   if r.type == "ATTR" and r.body.get("parentId") == cid
                   and r.body.get("key") == "Value")
        before = lines[idx]
        old = records.set_value(lines, "C13", "1uF")
        self.assertEqual(old, "100nF")
        # 逐字节比对：除 value 那一个字符串以外，这一行必须一模一样
        self.assertEqual(lines[idx], before.replace('"value":"100nF"', '"value":"1uF"', 1))
        self.assertEqual(len(lines[idx]), len(before) - len("100nF") + len("1uF"))

    def test_delete_component_does_not_touch_wires(self):
        lines = records.read_lines(self.sch)
        n_wire = sum(1 for ln in lines if '"type":"WIRE"' in ln)
        info = records.delete_component(lines, "R7")
        self.assertGreater(info["removedAttrs"], 0)
        self.assertEqual(sum(1 for ln in lines if '"type":"WIRE"' in ln), n_wire,
                         "引线不归器件，删器件不许删引线")

    def test_pcb_component_removal_keeps_pads_and_tracks(self):
        lines = records.read_lines(PCB)
        uid = "gge27"       # R5 的 Unique ID（与原理图同一颗）
        cid = records.find_pcb_component(lines, uid)
        self.assertTrue(cid)
        n_pad = sum(1 for ln in lines if '"type":"PAD"' in ln)
        n_line = sum(1 for ln in lines if '"type":"LINE"' in ln)
        info = records.delete_pcb_component(lines, cid)
        self.assertGreaterEqual(info["removedLines"], 1)
        self.assertEqual(sum(1 for ln in lines if '"type":"PAD"' in ln), n_pad,
                         "焊盘定义在封装里，多颗共用，不能删")
        self.assertEqual(sum(1 for ln in lines if '"type":"LINE"' in ln), n_line,
                         "走线不归器件，不能删")


class TestAudit(unittest.TestCase):
    def test_unplanned_change_is_caught(self):
        old = ['{"type":"ATTR","id":"a"}||{"key":"Value","value":"1uF"}|\n',
               '{"type":"WIRE","id":"w"}||{"net":"X"}|\n']
        new = ['{"type":"ATTR","id":"a"}||{"key":"Value","value":"1uF"}|\n',
               '{"type":"WIRE","id":"w"}||{"net":"Y"}|\n']
        v = audit.verify_line_changes(old, new, {})
        self.assertFalse(v["ok"])
        self.assertTrue(any("计划外" in i for i in v["issues"]), v["issues"])

    def test_expected_value_change_passes(self):
        old = ['{"type":"ATTR","id":"a"}||{"parentId":"c1","key":"Value","value":"1uF"}|\n',
               '{"type":"ATTR","id":"b"}||{"parentId":"c1","key":"Designator","value":"C1"}|\n']
        new = ['{"type":"ATTR","id":"a"}||{"parentId":"c1","key":"Value","value":"2.2uF"}|\n',
               '{"type":"ATTR","id":"b"}||{"parentId":"c1","key":"Designator","value":"C1"}|\n']
        v = audit.verify_line_changes(old, new, {"C1": ("1uF", "2.2uF")})
        self.assertTrue(v["ok"], v["issues"])


class TestGates(unittest.TestCase):
    def test_hold_is_not_written_without_a_signature(self):
        run = _FakeRun("HOLD", {"op": "revalue", "designator": "C13",
                                "from": "100nF", "to": "1uF"})
        res = writeback.write_copy(run, ROOT / "build" / "should-not-exist")
        self.assertFalse(res["ok"])
        self.assertIn("HOLD", res["issues"][0])
        self.assertFalse((ROOT / "build" / "should-not-exist").exists(),
                         "被拦下的改动不许留下任何文件")

    def test_unsupported_action_says_so_instead_of_guessing(self):
        # 换型已经实现了（同脚位换料），这里换一个真没做的：加器件。
        # 加器件要造新符号/新焊盘/新走线，不是"改几个字段"能证明的。
        run = _FakeRun("GO", {"op": "add", "designator": "R99"})
        res = writeback.write_copy(run, ROOT / "build" / "should-not-exist-2")
        self.assertFalse(res["ok"])
        self.assertIn("还没有写回实现", res["issues"][0])

    def test_copy_must_live_outside_the_source_project(self):
        run = _FakeRun("GO", {"op": "remove", "designator": "R7"})
        res = writeback.write_copy(run, FOUR / "copy-inside")
        self.assertFalse(res["ok"])
        self.assertIn("副本不能放在原工程里面", res["issues"][0])
        self.assertFalse((FOUR / "copy-inside").exists())


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestWritebackOnRealProject(unittest.TestCase):
    """真工程上跑一遍：改值、删除、批量。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="refit-emit-"))
        cls.before = project.snapshot(FOUR)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        assert project.diff_snapshot(cls.before, project.snapshot(FOUR))["same"], \
            "测试跑完把样本工程改了 —— 这是最严重的事故"

    def test_revalue_touches_one_component_and_proves_it(self):
        run = pipeline.run("把 C13 改成 1uF", str(FOUR))
        self.assertEqual(run.system_verdict, "GO", run.verdict_why)
        res = writeback.write_copy(run, self.tmp / "c13")
        self.assertTrue(res["ok"], res["issues"])

        after = load_design(self.tmp / "c13")
        self.assertEqual(after["components"]["C13"]["value"], "1uF")
        # 和它共用同一个器件定义的其它 8 颗必须一动不动
        for d in ("C2", "C9", "C10", "C11", "C12", "C16", "C17"):
            self.assertEqual(after["components"][d]["value"], "100nF",
                             f"{d} 被连带改了 —— 改一颗变成了改一类")
        self.assertEqual(len(after["components"]), len(run.ctx["graph"]["components"]))

        # 文件级：改 2 行（显示值 + Device 指针）、删 2 行旧行、增 4 行（新值 + 新指针 + 一份定义）
        self.assertEqual(res["counts"]["changed"], 2)
        self.assertEqual(res["counts"]["removed"], 2)
        self.assertEqual(res["counts"]["added"], 4)
        self.assertEqual(res["checks"]["lines"]["files"][0]["clones"], 1)

        # 原工程哈希不变（和临时目录里的副本不是同一个东西）
        self.assertTrue(res["checks"]["sourceUntouched"])
        # 变更单必须留在副本里，且写明"料号待选"
        md = (self.tmp / "c13" / "REFIT-CHANGES.md").read_text(encoding="utf-8")
        self.assertIn("料号", md)
        self.assertIn("待选", md)

    def test_removal_hits_both_sides_and_leaves_copper_alone(self):
        run = pipeline.run("删除 R7", str(FOUR))
        self.assertEqual(run.system_verdict, "GO", run.verdict_why)
        res = writeback.write_copy(run, self.tmp / "r7")
        self.assertTrue(res["ok"], res["issues"])

        after = load_design(self.tmp / "r7")
        self.assertNotIn("R7", after["components"])
        self.assertEqual(res["checks"]["pcb"]["before"] - res["checks"]["pcb"]["after"], 1)

        # 原理图的行数差 = 这颗器件的 COMPONENT + ATTR 行数；
        # 引线（LINE/WIRE）一行都不能少 —— 那是页面的东西
        old = SCH.read_text(encoding="utf-8")
        new = (self.tmp / "r7" / "sch" / "Schematic1" / "P1.esch2").read_text(encoding="utf-8")
        for tag in ('"type":"WIRE"', '"type":"LINE"'):
            self.assertEqual(old.count(tag), new.count(tag), f"{tag} 被动了")

        md = (self.tmp / "r7" / "REFIT-CHANGES.md").read_text(encoding="utf-8")
        self.assertIn("删掉连在这些器件焊盘上的引线与走线", md)

    def test_batch_revalue_clones_one_definition_per_part(self):
        run = pipeline.run("把 100nF 的电容都改成 1uF", str(FOUR))
        self.assertEqual(run.system_verdict, "GO", run.verdict_why)
        res = writeback.write_copy(run, self.tmp / "batch")
        self.assertTrue(res["ok"], res["issues"])
        n = len(res["values"])
        self.assertGreaterEqual(n, 5, res["values"])
        # 每颗都是"复制定义 + 改指针 + 改显示值"：改 2n 行、增 2n + 2n 行
        self.assertEqual(res["counts"]["changed"], 2 * n)
        self.assertEqual(res["counts"]["added"], 4 * n)
        after = load_design(self.tmp / "batch")
        for v in res["values"]:
            self.assertEqual(after["components"][v["designator"]]["value"], v["to"])
        # 网络一根线都没动
        before = run.ctx["graph"]
        self.assertEqual(set(before["nets"]), set(after["nets"]))


class TestSwapWriteback(unittest.TestCase):
    """换型写回：**只做同脚位换料**。

    这条边界不是保守，是物理的：连线画在符号脚位上，脚位一挪，页面上的引线
    就悬空。离线写回改不了那些线，所以"要动线的换型"必须拒绝 —— 拒绝时连
    副本目录都不建，不留半成品。
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="refit-swap-"))
        cls.before = project.snapshot(FOUR)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        assert project.diff_snapshot(cls.before, project.snapshot(FOUR))["same"], \
            "测试跑完把样本工程改了 —— 这是最严重的事故"

    @staticmethod
    def _nets(design):
        return {n: sorted(f"{m['designator']}.{m['pinNumber']}" for m in v)
                for n, v in design["nets"].items()}

    def test_same_pinout_swap_keeps_every_net(self):
        run = pipeline.run("把 U1 换成 STM32F103C8T6", str(FOUR))
        self.assertEqual(run.verdict, "GO", run.verdict_why)
        self.assertEqual(run.ctx["netsMoved"], [],
                         "这个型号本来不该动线；动了就说明判据算错")
        # 内核不同 → 系统判定 HOLD，要人签字。这是对的，不是缺陷。
        self.assertEqual(run.system_verdict, "HOLD")
        res = writeback.write_copy(run, self.tmp / "u1", allow_hold=True)
        self.assertTrue(res["ok"], res["issues"])
        self.assertTrue(res["checks"]["sourceUntouched"])

        after = load_design(self.tmp / "u1")
        self.assertEqual(after["components"]["U1"]["manufacturerPart"], "STM32F103C8T6")
        self.assertEqual(after["components"]["U1"]["supplierPart"], "C8734")
        # 网络成员逐条相同 —— 这是"换料没换线"的硬证据
        self.assertEqual(self._nets(after), self._nets(run.ctx["graph"]))
        # 器件数不变
        self.assertEqual(len(after["components"]), len(run.ctx["graph"]["components"]))

        # 原理图：改 4（型号/料号/厂商/Device 指针）、删 4、增 6（2 行新定义 + 4 行新值）
        files = {f["file"].replace("\\", "/"): f for f in res["checks"]["lines"]["files"]}
        sch = files["sch/Schematic1/P1.esch2"]
        self.assertEqual((sch["changed"], sch["removed"], sch["added"]), (4, 4, 6))
        pcb = files["pcb/PCB1.epcb2"]
        self.assertEqual((pcb["changed"], pcb["removed"], pcb["added"]), (2, 2, 4))
        self.assertGreaterEqual(sch["clones"] + pcb["clones"], 0)

        # PCB 侧两处都要换：Device 属性 + DeviceName，否则板上还是旧型号
        pcb_lines = records.read_lines(self.tmp / "u1" / "pcb" / "PCB1.epcb2")
        pid = records.find_pcb_component(pcb_lines, "gge9")
        new_uuid = records.get_attr(pcb_lines, pid, "Device")["value"]
        comp = next(r for r in records.iter_records(pcb_lines)
                    if r.type == "COMPONENT" and str(r.id) == pid)
        dn = json.loads(comp.body["attrs"]["DeviceName"])
        self.assertEqual(dn["uuid"], new_uuid)
        self.assertEqual(dn["name"], "STM32F103C8T6")
        # 封装 uuid 一动没动（同封装才有这次写回）
        self.assertEqual(records.get_attr(pcb_lines, pid, "Footprint")["value"],
                         "f3115d51c8c57bba")

    def test_swap_that_moves_pins_is_refused_and_leaves_nothing(self):
        run = pipeline.run("把 U1 换成 GD32E230C8T6", str(FOUR))
        self.assertEqual(sorted(run.ctx["netsMoved"]), ["3V3", "GND"],
                         "GD32E230 少两个电源脚，这两条网络的成员会变")
        dest = self.tmp / "u1-gd32"
        res = writeback.write_copy(run, dest, allow_hold=True)
        self.assertFalse(res["ok"])
        why = " ".join(res["issues"])
        self.assertIn("3V3", why)
        self.assertIn("GND", why)
        # 拒绝时连目录都不许建：不留半成品
        self.assertFalse(dest.exists(), "被拒绝却留下了副本目录")

    def test_clone_as_part_does_not_touch_the_shared_definition(self):
        lines = records.read_lines(SCH)
        users = records.device_users(lines)
        dev = next(u for u, ds in users.items() if len(ds) >= 2)
        before = records.device_attrs(lines, dev)
        records.clone_device_as_part(lines, dev, "aaaabbbbccccdddd",
                                    {"name": "STM32F103C8T6", "lcsc": "C8734"})
        self.assertEqual(records.device_attrs(lines, dev), before,
                         "共用定义被改了 —— 换一颗变成换一类")
        new = records.device_attrs(lines, "aaaabbbbccccdddd")
        self.assertEqual(new["Manufacturer Part"], "STM32F103C8T6")
        self.assertEqual(new["Supplier Part"], "C8734")
        # 结构字段沿用：符号/封装/3D 决定脚位与摆放，绝不能跟着换
        for k in ("Symbol", "Footprint", "3D Model", "Designator"):
            if k in before:
                self.assertEqual(new[k], before[k], f"{k} 不该被换掉")
        # 描述旧料的规格必须清空（否则属性表里会出现"RISC-V 144MHz 的 STM32"）
        self.assertEqual(new.get("CPU Core", ""), "")
        self.assertEqual(new.get("CPU Maximum Speed", ""), "")
        self.assertEqual(new.get("Program Storage Size", ""), "")
        self.assertEqual(new.get("Datasheet", ""), "")

    def test_swap_is_a_noop_on_the_same_part(self):
        run = pipeline.run("把 U1 换成 CH32V203C8T6", str(FOUR))
        self.assertEqual(run.verdict, "HOLD")
        res = writeback.write_copy(run, self.tmp / "u1-same", allow_hold=True)
        self.assertFalse(res["ok"])
        self.assertIn("不用换", " ".join(res["issues"]) or run.verdict_why)
