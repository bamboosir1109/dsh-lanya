"""Narrow UIA fixtures. Never inspect the actual desktop."""
from pathlib import Path
import sys
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import computer_controls as controls
import computer_display as display
import computer_sky as sky
from life_state import LifeError


class Element:
    def __init__(self, kind, label="", children=(), **changes):
        self.CurrentControlType = kind
        self.CurrentName = label
        self.CurrentNativeWindowHandle = 8
        self.CurrentProcessId = 5
        self.CurrentIsPassword = self.CurrentIsOffscreen = False
        self.CurrentIsEnabled = True
        self.CurrentBoundingRectangle = Row(left=10, top=14, right=20, bottom=20)
        self.children = children
        self.__dict__.update(changes)

    def FindAll(self, scope, condition):
        prop, value = condition
        selected = [k for k in self.children if getattr(k, prop, None) == value]
        return Row(Length=len(selected), GetElement=selected.__getitem__)

    def GetCurrentPropertyValueEx(self, prop, ignore_default):
        if prop == "value" and ignore_default:
            return self.value
        if prop == "maximum" and ignore_default:
            return getattr(self, "maximum", max(self.value, 400))
        if prop == "range" and ignore_default:
            return self.value
        raise AssertionError()


api = Row(TreeScope_Descendants=4, UIA_AutomationIdPropertyId="CurrentAutomationId",
          UIA_TextControlTypeId="text", UIA_GroupControlTypeId="group", UIA_CustomControlTypeId="custom",
          UIA_ControlTypePropertyId="CurrentControlType", UIA_StatusBarControlTypeId="bar",
          UIA_SliderControlTypeId="slider", UIA_RangeValueValuePropertyId="range",
          UIA_ButtonControlTypeId="button", UIA_RangeValueMaximumPropertyId="maximum",
          UIA_ValueValuePropertyId="value")
identity = dict(hwnd=8, pid=5, last=12)


def sample(app, *children, check=lambda: None, **changes):
    window = Element("window", children=children, **changes)
    ui = Row(CreatePropertyCondition=lambda a,b: (a,b), ElementFromHandle=lambda h: window)
    with patch.object(display.time, "sleep"):
        return display.sample(ui, api, app, identity, check)


class DisplayTests(unittest.TestCase):
    def test_screen_reader_values_keep_their_digits(self):
        for label, expected in [("显示为 −123,456.789","-123456.789"), ("Display is 9.5e+20","9.5e+20"),
                                ("0","0"), ("7"*31,"7"*31)]:
            with self.subTest(label=label):
                self.assertEqual(display.number(label), {"number":expected})
        for value in ("1,2","1 000","0.1.2","5\n","Display is 4 point","1 / 0",
                      "4+5","显示为 3，点下一项","9"*49,None,42,""):
            self.assertIsNone(display.number(value))

    def test_calculator_uses_one_exact_control_in_this_process(self):
        field = Element("group", "显示为 18", CurrentAutomationId="CalculatorResults")
        other = Element("text", "7", CurrentAutomationId="history")
        self.assertEqual(sample("calculator", field, other), {"number":"18"})
        self.assertIsNone(sample("calculator", field, field))
        self.assertIsNone(sample("word", field))
        self.assertIsNone(sample("calculator", other))
        for changes in (dict(CurrentIsPassword=True), dict(CurrentProcessId=7),
                        dict(CurrentIsEnabled=False), dict(CurrentIsOffscreen=True)):
            self.assertIsNone(sample("calculator", field, **changes))
            self.assertIsNone(sample("calculator", Element("text","1",CurrentAutomationId="CalculatorResults",**changes)))
        self.assertIsNone(sample("calculator", field, CurrentNativeWindowHandle=9))
        field.CurrentControlType = "edit"
        self.assertIsNone(sample("calculator", field))
        field.CurrentControlType = "text"
        field.CurrentBoundingRectangle.right = 10
        self.assertIsNone(sample("calculator", field))

    def test_zoom_only_from_a_single_status_slider(self):
        zoom = Element("slider","缩放",value=110)
        bar = Element("bar", children=[zoom])
        for app in ("word","excel"):
            self.assertEqual(sample(app,bar), {"zoom_percent":110})
            self.assertIsNone(sample(app,zoom))
            self.assertIsNone(sample(app,bar,bar))
            self.assertIsNone(sample(app,Element("bar",children=[zoom,zoom])))
        zoom.CurrentName = "Volume"
        self.assertIsNone(sample("word",bar))
        zoom.CurrentName = "Zoom"
        zoom.value = 420
        self.assertEqual(sample("word",bar), {"zoom_percent":420})
        for value in (420,0,True,130.1,"110",None):
            zoom.value = value
            self.assertIsNone(sample("excel",bar))

    def test_zoom_confirms_nonlinear_ranges_with_the_status_buttons(self):
        slider = Element("slider", "缩放", value=1000, maximum=5000)
        caption = Element("button", "缩放 100%")
        peer = Element("button", "放大(Ctrl +)", value="100")
        bar = Element("bar", children=[slider, caption, peer])
        self.assertEqual(sample("word", bar), {"zoom_percent":100})
        slider.maximum = 2000
        slider.value = 1020
        caption.CurrentName = "缩放 108%"
        self.assertIsNone(sample("word", bar))
        peer.value = "108"
        self.assertEqual(sample("word", bar), {"zoom_percent":108})
        self.assertIsNone(sample("word", Element("bar", children=[slider, caption])))
        slider.maximum = 5000
        slider.value = 400
        peer.value = "40"
        self.assertIsNone(sample("word", bar))
        self.assertIsNone(sample("word", Element("bar", children=[slider])))
        caption.CurrentName = "Zoom level 40%"
        self.assertEqual(sample("excel", bar), {"zoom_percent":40})
        self.assertIsNone(sample("word", Element("bar", children=[slider, caption, caption, peer])))
        for changes in (dict(CurrentProcessId=6), dict(CurrentIsOffscreen=True),
                        dict(CurrentIsPassword=True), dict(CurrentIsEnabled=False)):
            alternate = Element("button", "缩放 40%", **changes)
            self.assertIsNone(sample("word", Element("bar", children=[slider, alternate, peer])))
        caption.CurrentName = "缩放 400%"
        peer.value = "400"
        slider.value = 4000
        self.assertEqual(sample("excel", bar), {"zoom_percent":400})
        peer.value = "401"
        slider.value = 4010
        caption.CurrentName = "缩放 401%"
        self.assertIsNone(sample("excel", bar))

    def test_excel_disambiguates_status_buttons_from_track_and_caption(self):
        ui = Row(CreatePropertyCondition=lambda a, b: (a, b))
        def part(kind, name, start, end, value=""):
            return Element(kind, name, value=value, GetRuntimeId=lambda: [start, end],
                           CurrentBoundingRectangle=Row(left=start, top=0, right=end, bottom=20))
        left = part("button", "缩小", 3, 20, "100")
        right = part("button", "放大", 120, 137, "100")
        bar = Element("bar", children=[left, part("slider", "缩放", 20, 120, 1000),
                    part("button", "缩小", 20, 60), part("button", "放大", 80, 120),
                    right, part("text", "缩放 100%", 137, 193)])
        bar.children[1].maximum = 2000
        self.assertEqual(sample("excel", bar), {"zoom_percent":100})
        pair = controls.office_pair(ui, api, bar, 5)
        self.assertEqual([n for _, n in pair], [left, right])
        self.assertEqual([r["name"] for r, _ in pair], ["缩小", "放大"])
        right.value = "108"
        self.assertIsNone(sample("excel", bar))
        for changes in (dict(CurrentProcessId=9), dict(CurrentIsPassword=True), dict(CurrentIsOffscreen=True)):
            with patch.multiple(left, **changes):
                self.assertEqual(controls.office_pair(ui, api, bar, 5), [])
        bar.children.append(right)
        self.assertEqual(controls.office_pair(ui, api, bar, 5), [])
        self.assertTrue(sky.needs_zoom("excel", {"truncated": True}))
        self.assertTrue(sky.needs_zoom("excel", {"controls": []}))
        self.assertTrue(sky.needs_zoom("excel", {"controls": [pair[1][0]] * 2}))
        self.assertFalse(sky.needs_zoom("excel", {"controls": [pair[1][0]]}))
        self.assertFalse(sky.needs_zoom("calculator", {"truncated": True}))

    def test_change_or_revocation_cannot_return_a_prior_value(self):
        field = Element("text","2", CurrentAutomationId="CalculatorResults")
        turn = iter([None,"change",None,None])
        def check():
            if next(turn) == "change":
                field.CurrentName = "3"
        self.assertIsNone(sample("calculator",field,check=check))
        with patch("computer_display.one",return_value={"number":"3"}) as read:
            def revoke():
                if read.call_count == 2:
                    raise LifeError("handoff_ended")
            with self.assertRaisesRegex(LifeError,"handoff_ended"):
                sample("calculator",field,check=revoke)

    def test_reading_needs_a_fresh_display_grant_and_rechecks_after_timeout(self):
        grant = dict(app="calculator", identity=identity)
        with patch("computer_sky.process",side_effect=LifeError("application_timeout")) as process:
            for extra in ({},dict(readout=False),dict(readout=1)):
                self.assertIsNone(sky.reading(Path("."), {**grant,**extra}, lambda:None))
            process.assert_not_called()
            grant["readout"] = True
            self.assertIsNone(sky.reading(Path("."), grant, lambda:None))
            self.assertEqual(process.call_count,1)
            def revoke():
                if process.call_count==2:
                    raise LifeError("handoff_ended")
            with self.assertRaisesRegex(LifeError,"handoff_ended"):
                sky.reading(Path("."), grant, revoke)
