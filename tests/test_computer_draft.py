"""Draft permission, one-use transport, readback and interrupted write tests.

No real desktop, network or user profile. The writer is an isolated fake.
"""
from contextlib import ExitStack
from pathlib import Path
import secrets
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from life_state import LifeError, Store, key
import computer_draft as draft
import computer_runtime as kit
import computer_tasks as tasks


class DraftTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(kit.mkdir(self.root / "data"), "a" * 32)
        self.base = kit.folder(self.store, create=True)
        self.at = int(time.time() * 1000)
        self.config = dict(version=kit.VERSION, status="ready", actor=self.store.actor, enabled=True,
                           revision=4, screen_since=self.at-1500, vision_since=self.at-1300, window_since=self.at-1100)
        self.save()
        self.identity = dict(pid=22, hwnd=33, last=7, exe="editor.exe")
        helpers = ExitStack()
        self.addCleanup(helpers.close)
        self.fg = helpers.enter_context(patch.object(draft, "foreground", return_value=self.identity))
        self.package = helpers.enter_context(patch.object(draft, "package", return_value="Example.Editor"))
        self.worker = helpers.enter_context(patch.object(draft, "process", side_effect=self.write_once))
        self.text = "蓝莓面包，等会儿来取"
        self.req = dict(tool="qq_draft_transport", cwd=str(self.root), agent_preset="fixture",
                        conversation_key="private:101", job=secrets.token_hex(16), revision=4,
                        draft_at=self.at, direct_text="请把「"+self.text+"」写进那个框",
                        args=dict(action="draft", text=self.text), origin=self.picture())

    def save(self, **changes):
        kit.save(self.base / "state.json", {**self.config, **changes})

    def picture(self):
        args = dict(tool="qq_screen_transport", cwd=str(self.root), agent_preset="fixture",
                    conversation_key="private:101", job=secrets.token_hex(16), revision=4, screen_at=self.at-500)
        def call(action):
            return tasks.screen_request(self.store, dict(args, args={"action": action}))
        with patch("computer_screen.primary", return_value=b"synthetic-frame"):
            frame = call("capture")
        call("authorize")
        call("accepted")
        return dict(job=args["job"], revision=4, screen_at=args["screen_at"], anchor=frame.get("draft_anchor"))

    def write_once(self, cmd, payload, guard, timeout, *, commit):
        self.assertEqual(payload["text"], self.text)
        self.assertNotIn(self.text, str(cmd))
        self.assertEqual(payload["identity"], self.identity)
        if self.package.return_value == "Example.Editor":
            self.assertEqual(timeout, 5 + .024 * len(self.text))
        self.assertNotIn("direct_text", payload)
        self.assertNotIn("args", payload)
        self.assertEqual(tasks.receipts(self.store,self.req["job"])[0]["status"], "running")
        guard()
        commit()
        self.assertEqual(tasks.receipts(self.store,self.req["job"])[0]["status"], "unconfirmed")
        guard()
        return True

    def invoke(self, **changes):
        return draft.dispatch(self.store, {**self.req, **changes})

    def test_screen_anchor_and_done_receipt_are_single_use_without_content(self):
        self.assertEqual(self.invoke(), dict(revision=4, verified=True, submitted=False))
        self.assertEqual(tasks.receipts(self.store,self.req["job"])[0]["status"], "done")
        with self.assertRaisesRegex(LifeError, "draft_already_attempted"):
            self.invoke()
        self.worker.assert_called_once()
        for file in self.base.rglob("*.json"):
            data = file.read_text("utf8")
            for token in (self.text, "editor.exe", "synthetic-frame", self.req["origin"]["anchor"]):
                self.assertNotIn(token, data)

    def test_named_application_without_screen_needs_exact_delegated_package(self):
        self.save(vision_since=None, screen_since=None)
        args = dict(self.req["args"], window="Editor")
        with self.assertRaisesRegex(LifeError,"draft_target_required"):
            self.invoke(origin=None)
        for label in ("ExtraEditor", "Editor2", "Edit"):
            with self.assertRaises(LifeError):
                self.invoke(origin=None, direct_text=label+self.req["direct_text"], args=args)
        self.package.return_value = "Example.Terminal"
        with self.assertRaisesRegex(LifeError, "draft_application_unavailable"):
            self.invoke(origin=None, args=dict(args,window="Terminal"), direct_text="Terminal "+self.text)
        self.package.return_value = "Example.Editor"
        self.assertTrue(self.invoke(origin=None, args=args, direct_text="用 Editor "+self.req["direct_text"])["verified"])
        self.worker.assert_called_once()

    def test_no_ambient_authority_or_other_actions(self):
        for change in (dict(origin=None), dict(button="click"), dict(revision=3), dict(revision=True),
                       dict(draft_at=self.at-46000), dict(draft_at=self.at+5000), dict(draft_at=False),
                       dict(args=dict(action="press", text=self.text)),
                       dict(args=dict(action="draft", text=self.text, send=True)),
                       dict(direct_text="消息里没有提供要填的段落"), dict(direct_text=self.text)):
            with self.assertRaises(LifeError):
                self.invoke(**change)
        for next_state in (dict(vision_since=None),dict(screen_since=None),dict(window_since=None),
                           dict(window_since=self.at+1),dict(enabled=False),dict(revision=5)):
            self.save(**next_state)
            with self.assertRaises(LifeError):
                self.invoke()
        self.save()
        with patch.object(draft,"handoff",return_value=dict(status="lent")):
            with self.assertRaisesRegex(LifeError,"window_in_use"):
                self.invoke()
        self.worker.assert_not_called()

    def test_picture_must_be_accepted_once_and_still_match(self):
        origin = self.req["origin"]
        for change in (dict(anchor="f"*32),dict(job="e"*32),dict(screen_at=self.at-301000),
                       dict(screen_at=self.at+1),dict(revision=1),dict(hwnd=123)):
            with self.assertRaises(LifeError):
                self.invoke(origin={**origin, **change})
        for field in ("pid","last","hwnd","exe"):
            self.fg.return_value = {**self.identity, field:99}
            with self.assertRaisesRegex(LifeError,"draft_wrong_window"):
                self.invoke()
        self.fg.return_value = self.identity
        jobs = origin["job"]
        tasks.note(self.store, jobs, key("screen", jobs), "screenshot", "unconfirmed")
        with self.assertRaisesRegex(LifeError,"draft_stale_picture"):
            self.invoke()
        self.worker.assert_not_called()

    def test_changing_window_during_picture_removes_anchor_only(self):
        self.fg.side_effect = [self.identity, dict(self.identity,last=8)]
        self.assertIsNone(self.picture()["anchor"])
        self.worker.assert_not_called()

    def test_precommit_cancel_and_postcommit_failure_stay_consumed(self):
        for phase in ("before", "after", "withdrawn", "lost"):
            self.save()
            job = secrets.token_hex(16)
            def writer(cmd, payload, guard, timeout, *, commit):
                if phase != "before":
                    commit()
                if phase != "lost":
                    if phase == "withdrawn":
                        self.save(window_since=None)
                    else:
                        self.save(revision=5)
                    guard()
                return False
            self.worker.side_effect = writer
            with self.assertRaisesRegex(LifeError, "computer_stopped" if phase=="before" else "draft_unconfirmed_no_retry"):
                self.invoke(job=job)
            self.save()
            status=tasks.receipts(self.store,job)[0]["status"]
            self.assertEqual(status,"error" if phase=="before" else "unconfirmed")
            with self.assertRaisesRegex(LifeError,"draft_already_attempted"):
                self.invoke(job=job)

    def test_literal_single_line_no_secret_control_or_surrogate(self):
        for sample in ("", " ", " leading", "trailing ", "x\ny", "a\rb", "a\tb", "\u200b", "\u2028",
                       "\u2029", "\u202e", "\ud800", "x"*501, "密码=example", "OTP: sample"):
            with self.assertRaises(LifeError):
                draft.literal(sample, "填进编辑器 "+sample)
        self.assertEqual(draft.literal("海盐，2 个！","放进框里「海盐，2 个！」"), "海盐，2 个！")

    def test_long_draft_reads_one_snapshot_per_guard_and_stops_at_expiry(self):
        self.text = "星🌟海岸" * 125
        self.assertEqual(len(self.text), 500)
        calls = []
        def write(cmd, payload, guard, timeout, *, commit):
            self.assertEqual(timeout, 17)
            with patch.object(kit, "state", wraps=kit.state) as lookup:
                guard()
                lookup.assert_called_once_with(self.store)
            commit()
            with patch.object(draft.time, "time", return_value=self.at / 1000 + 46):
                try:
                    guard()
                except LifeError as error:
                    calls.append(error.code)
                    raise
            return True
        self.worker.side_effect = write
        with self.assertRaisesRegex(LifeError, "draft_unconfirmed_no_retry"):
            self.invoke(args=dict(action="draft", text=self.text), direct_text="填入「"+self.text+"」")
        self.assertEqual(calls, ["handoff_ended"])

    def test_changed_control_or_existing_draft_rejected_before_commit(self):
        chosen = object()
        for occupied in (" ", "x", "\n", "别人的草稿"):
            pattern = NS(CurrentValue=occupied, SetValue=Mock())
            with self.assertRaisesRegex(LifeError, "draft_occupied"):
                draft.fill(None, lambda:(chosen,pattern), self.text, lambda:None, self.fail)
            pattern.SetValue.assert_not_called()
        pattern = NS(CurrentValue="", SetValue=Mock())
        ui = NS(CompareElements=lambda a,b:a is b)
        with self.assertRaisesRegex(LifeError, "draft_wrong_window"):
            draft.fill(ui,lambda:(object(),pattern),self.text,lambda:None,self.fail)
        pattern.SetValue.assert_not_called()

    def test_readback_must_survive_rerender(self):
        ui = NS(CompareElements=lambda a,b:a is b)
        chosen,pattern = object(), NS(CurrentValue="")
        pattern.SetValue = Mock(side_effect=lambda text:setattr(pattern,"CurrentValue",text))
        def render(delay):
            if delay>.1:
                pattern.CurrentValue=""
        with patch.object(draft.time, "sleep", side_effect=render):
            with self.assertRaisesRegex(LifeError,"draft_unconfirmed_no_retry"):
                draft.fill(ui,lambda:(chosen,pattern),self.text,lambda:None,lambda:None)
        pattern.SetValue.assert_called_once_with(self.text)

    def rich_editor(self, calls):
        api = NS(TreeScope_Element=1, AutomationElementMode_None=0,
                 UIA_ProcessIdPropertyId=1, UIA_HasKeyboardFocusPropertyId=2,
                 UIA_IsOffscreenPropertyId=3, UIA_IsPasswordPropertyId=4, UIA_IsEnabledPropertyId=5)
        def request():
            fields = []
            return NS(fields=fields, AddProperty=fields.append)
        ui = NS(CreateCacheRequest=request)
        state = NS(CachedProcessId=self.identity["pid"], CachedHasKeyboardFocus=True,
                   CachedIsOffscreen=False, CachedIsPassword=False, CachedIsEnabled=True)
        def snapshot(req):
            self.assertEqual(req.TreeScope, api.TreeScope_Element)
            self.assertEqual(req.AutomationElementMode, api.AutomationElementMode_None)
            self.assertCountEqual(req.fields, [1, 2, 3, 4, 5])
            return NS(**vars(state))
        item = NS(BuildUpdatedCache=Mock(side_effect=snapshot))
        writer = draft.RichDraft(ui, api, item, self.identity, lambda: calls.append(1), NS(CurrentValue=""))
        return writer, state, item.BuildUpdatedCache

    def test_only_printable_units_reach_the_bound_render_window(self):
        writes = []
        def send(handle, msg, code, *unused):
            writes.append((handle.value, msg, code))
            return 1
        calls = []
        writer, state, reads = self.rich_editor(calls)
        with patch.object(draft.ctypes, "WinDLL", create=True, return_value=NS(SendMessageTimeoutW=send)):
            writer.SetValue("蓝A")
            self.assertEqual(writes, [(33,0x102,ord("蓝")), (33,0x102,65)])
            self.assertEqual(calls, [1,1])
            for char in ("\r", "\n", "\t", "\x1b", "\u2029"):
                with self.assertRaises(LifeError):
                    writer.SetValue(char)
            self.assertEqual(reads.call_count, 2)
            for field, value in (("CachedHasKeyboardFocus", False), ("CachedIsPassword", True),
                                 ("CachedIsOffscreen", True), ("CachedIsEnabled", False), ("CachedProcessId", 777)):
                with self.subTest(field=field), patch.object(state, field, value):
                    with self.assertRaisesRegex(LifeError, "draft_wrong_window"):
                        writer.SetValue("停")
            self.fg.return_value = dict(self.identity, last=10)
            with self.assertRaises(LifeError):
                writer.SetValue("停")
        self.assertEqual(len(writes),2)

    def test_editor_rechecks_focus_before_second_utf16_unit(self):
        writer, state, reads = self.rich_editor([])
        units = []
        def send(handle, msg, code, *unused):
            units.append(code)
            state.CachedHasKeyboardFocus = False
            return 1
        with patch.object(draft.ctypes, "WinDLL", create=True, return_value=NS(SendMessageTimeoutW=send)):
            with self.assertRaisesRegex(LifeError, "draft_wrong_window"):
                writer.SetValue("🌱后面的字")
        self.assertEqual(reads.call_count, 2)
        self.assertEqual(units, [0xD83C])

    def test_distinguishes_empty_paragraph_from_an_intentional_line_break(self):
        marker = NS(CurrentValue="\n")
        view = draft.EmptyParagraph(marker)
        self.assertEqual(view.CurrentValue, "")
        for original in ("\n\n", " ", "\n ", "纸船\n"):
            marker.CurrentValue = original
            self.assertEqual(view.CurrentValue, original)

    def test_unconfirmed_draft_has_no_send_status_or_body(self):
        job=self.req["job"]
        tasks.note(self.store, job, key("draft",job), "draft", "unconfirmed")
        info=tasks.active_state(self.store)
        self.assertTrue(info["draft_supported"])
        recent=info["recent"][0]
        self.assertEqual(recent["status"], "draft_unknown")
        self.assertEqual(recent["code"], "draft_unconfirmed_no_retry")
        self.assertNotIn(self.text, str(info))
