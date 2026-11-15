"""DB-free tests for the reminder template and channel detection (python manage.py test)."""

from datetime import datetime, time
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from reminders.models import DEFAULT_TEMPLATE, ColdClient
from reminders.service import (
    _deal_phrase,
    busy_deals,
    deals_on_process_stages,
    _parse_b24_time,
    classify_connector,
    client_replies,
    delivery_errors,
    in_send_window,
    in_work_stages,
    is_dead_chat,
    is_final_refusal,
    is_stop_reply,
    lost_stage,
    render_template,
    short_result,
)
from reminders.views import _order_cold, bot_state, queue_finish_date, silence_buckets, stale_form


class RenderTemplateTests(SimpleTestCase):
    values = {"имя": "Иван", "менеджер": "Анна Петрова", "компания": "КаменьПро", "по_сделке": " по «Столешница»"}

    def test_fills_every_placeholder(self):
        text = render_template(DEFAULT_TEMPLATE, self.values)

        self.assertTrue(text.startswith("Иван, добрый день! Это Анна Петрова из КаменьПро."))
        self.assertIn("актуален ли ещё ваш запрос по «Столешница»?", text)
        self.assertNotIn("{", text)

    def test_without_name_the_greeting_stays_polite(self):
        text = render_template(DEFAULT_TEMPLATE, {**self.values, "имя": ""})

        self.assertTrue(text.startswith("Добрый день! Это Анна Петрова"))

    def test_without_manager_the_intro_stays_readable(self):
        text = render_template(DEFAULT_TEMPLATE, {**self.values, "менеджер": ""})

        self.assertIn("Это КаменьПро.", text)

    def test_open_line_deal_titles_are_hidden(self):
        self.assertEqual(_deal_phrase([{"TITLE": "Stanislav - Открытая линия"}]), "")
        self.assertEqual(_deal_phrase([{"TITLE": "Столешница"}]), " по «Столешница»")

    def test_without_deal_there_is_no_dangling_space(self):
        text = render_template(DEFAULT_TEMPLATE, {**self.values, "по_сделке": ""})

        self.assertIn("ваш запрос?", text)


class ClassifyConnectorTests(SimpleTestCase):
    def test_telegram_and_max_are_allowed(self):
        self.assertEqual(classify_connector("telegrambot"), "telegram")
        self.assertEqual(classify_connector("wz_telegram"), "telegram")
        self.assertEqual(classify_connector("wz_max"), "max")

    def test_wazzup_is_recognised_for_the_line_filter(self):
        self.assertEqual(classify_connector("wazzup"), "wazzup")

    def test_whatsapp_connectors_share_one_channel(self):
        self.assertEqual(classify_connector("wz_whatsapp_c2414d066"), "whatsapp")
        self.assertEqual(classify_connector("olchat_wa_connector_2"), "whatsapp")
        self.assertEqual(classify_connector("whatsappbytwilio"), "whatsapp")

    def test_unknown_connectors_are_skipped(self):
        self.assertIsNone(classify_connector("livechat"))
        self.assertIsNone(classify_connector(""))


class ClientWaitsForAnswerTests(SimpleTestCase):
    """The newest authored message of the client's chat decides who is waiting."""

    def make_run(self, dialog):

        from reminders import service

        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = None
        run.now = timezone.make_aware(datetime(2026, 11, 9, 12, 0))
        patcher = mock.patch.object(service, "call", return_value=dialog)
        patcher.start()
        self.addCleanup(patcher.stop)
        return run

    users = [{"id": 10, "connector": True}, {"id": 1, "connector": False}]

    def test_client_wrote_last_a_moment_ago(self):
        messages = [{"id": 3, "author_id": 1}, {"id": 5, "author_id": 10, "date": "2026-11-08T18:00:00+03:00"}, {"id": 6, "author_id": 0}]
        run = self.make_run({"messages": messages, "users": self.users})

        self.assertTrue(run._client_waits_for_answer(7))

    def test_an_old_closing_word_from_the_client_does_not_block(self):
        messages = [{"id": 3, "author_id": 1}, {"id": 5, "author_id": 10, "date": "2026-08-05T21:50:00+03:00", "text": "Понял, спасибо"}]
        run = self.make_run({"messages": messages, "users": self.users})

        self.assertFalse(run._client_waits_for_answer(7))

    def test_the_consent_text_in_the_clients_name_is_not_a_message(self):
        messages = [{"id": 5, "author_id": 10, "date": "2026-11-09T11:00:00+03:00", "text": "Продолжая общение в этом чате, вы даете согласие"}]
        run = self.make_run({"messages": messages, "users": self.users})

        self.assertFalse(run._client_waits_for_answer(7))

    def test_manager_wrote_last(self):
        run = self.make_run({"messages": [{"id": 5, "author_id": 10}, {"id": 8, "author_id": 1}], "users": self.users})

        self.assertFalse(run._client_waits_for_answer(7))

    def test_no_session(self):
        run = self.make_run({})

        self.assertFalse(run._client_waits_for_answer(99))


class ParseB24TimeTests(SimpleTestCase):
    def test_portal_format(self):
        parsed = _parse_b24_time("27.10.2026 18:58:46")

        self.assertEqual((parsed.day, parsed.month, parsed.hour, parsed.minute), (27, 10, 18, 58))
        self.assertIsNotNone(parsed.tzinfo)

    def test_iso_and_empty(self):
        self.assertEqual(_parse_b24_time("2026-10-27T18:58:46+03:00").hour, 18)
        self.assertIsNone(_parse_b24_time(""))


class WorkStageTests(SimpleTestCase):
    def test_all_open_deals_on_work_stages(self):
        self.assertTrue(in_work_stages([{"STAGE_ID": "NEW"}, {"STAGE_ID": "C1:NEW"}], ["NEW", "C1:NEW"]))

    def test_one_deal_further_down_means_the_client_is_in_progress(self):
        self.assertFalse(in_work_stages([{"STAGE_ID": "NEW"}, {"STAGE_ID": "MEASURE"}], ["NEW"]))

    def test_a_client_without_open_deals_is_not_taken(self):
        self.assertFalse(in_work_stages([], ["NEW"]))


class SilenceBucketsTests(SimpleTestCase):
    def test_buckets_cover_every_silence_from_the_threshold(self):
        self.assertEqual(silence_buckets(14), [("month", 14, 30), ("quarter", 30, 90), ("year", 90, 365), ("older", 365, None)])

    def test_a_long_threshold_drops_the_shorter_buckets(self):
        self.assertEqual(silence_buckets(45), [("quarter", 45, 90), ("year", 90, 365), ("older", 365, None)])


class OrderColdTests(SimpleTestCase):
    def test_header_sort_orders_by_the_column(self):
        ordered = _order_cold(ColdClient.objects.none(), {"sort": "amount", "order": "desc"})
        self.assertEqual(ordered.query.order_by, ("-deal_amount", "id"))

    def test_ascending_is_the_default_direction(self):
        ordered = _order_cold(ColdClient.objects.none(), {"sort": "last_contact"})
        self.assertEqual(ordered.query.order_by, ("last_communication_at", "id"))

    def test_unknown_sort_falls_back_to_the_freshest_contact_first(self):
        ordered = _order_cold(ColdClient.objects.none(), {"sort": "manager_name"})
        self.assertEqual(ordered.query.order_by, ("-last_communication_at", "id"))


class BusyDealsTests(SimpleTestCase):
    def test_deals_with_a_process_element_are_busy(self):
        from reminders import service

        items = {1054: [{"id": 1, "parentId2": 93115}, {"id": 2, "parentId2": None}], 1078: [{"id": 3, "parentId2": 90000}]}

        with mock.patch.object(service, "list_all", side_effect=lambda account, method, params: iter(items[params["entityTypeId"]])):
            self.assertEqual(busy_deals(None, [1054, 1078]), {93115, 90000})

    def test_nothing_is_asked_without_processes_or_deals(self):
        from reminders import service

        with mock.patch.object(service, "list_all") as list_all:
            self.assertEqual(busy_deals(None, [], None), set())
            self.assertEqual(busy_deals(None, [1054], []), set())
            list_all.assert_not_called()


class ProcessStageTests(SimpleTestCase):
    def test_only_deals_whose_element_waits_on_a_chosen_stage_match(self):
        from reminders import service

        items = [
            {"id": 1, "parentId2": 93115, "stageId": "DT1038_13:PREPARATION"},
            {"id": 2, "parentId2": 93117, "stageId": "DT1038_13:NEW"},
            {"id": 3, "parentId2": None, "stageId": "DT1038_13:PREPARATION"},
        ]

        with mock.patch.object(service, "list_all", return_value=iter(items)) as list_all:
            self.assertEqual(deals_on_process_stages(None, ["1038:DT1038_13:PREPARATION"]), {93115})
            self.assertEqual(list_all.call_args.args[2]["entityTypeId"], 1038)

    def test_malformed_keys_ask_nothing(self):
        from reminders import service

        with mock.patch.object(service, "list_all") as list_all:
            self.assertEqual(deals_on_process_stages(None, ["nonsense", ""]), set())
            list_all.assert_not_called()


class PickChatTests(SimpleTestCase):
    """A chat that came in through a lead hangs on the deal, not on the contact."""

    def _run(self, chats_by_entity):
        from reminders import service

        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = mock.Mock(member_id="m")
        run.settings = mock.Mock(allowed_lines=[])
        run._crm_chats = lambda entity_type, entity_id: chats_by_entity.get((entity_type, entity_id), [])
        run._failed_chats = lambda contact_id: {7}
        return run

    def test_a_chat_the_messenger_refused_gives_way_to_another(self):
        run = self._run({("CONTACT", 1): [{"CHAT_ID": "7", "CONNECTOR_ID": "wz_max_c1"}, {"CHAT_ID": "4", "CONNECTOR_ID": "wz_telegram_c1"}]})
        chat = run._pick_chat(1)
        self.assertEqual((chat["CHAT_ID"], chat["channel"]), ("4", "telegram"))

    def test_the_contact_chat_wins_when_it_exists(self):
        run = self._run({("CONTACT", 1): [{"CHAT_ID": "5", "CONNECTOR_ID": "telegrambot"}], ("DEAL", 9): [{"CHAT_ID": "8", "CONNECTOR_ID": "telegrambot"}]})
        chat = run._pick_chat(1, deal_ids=[9])
        self.assertEqual((chat["CHAT_ID"], chat["owner_type"], chat["owner_id"]), ("5", "CONTACT", 1))

    def test_the_deal_is_tried_when_the_contact_has_no_chat(self):
        run = self._run({("DEAL", 9): [{"CHAT_ID": "8", "CONNECTOR_ID": "wz_telegram_c1"}]})
        chat = run._pick_chat(1, deal_ids=[9])
        self.assertEqual((chat["CHAT_ID"], chat["owner_type"], chat["owner_id"], chat["channel"]), ("8", "DEAL", 9, "telegram"))

    def test_no_chat_anywhere(self):
        self.assertIsNone(self._run({})._pick_chat(1, deal_ids=[9]))


class FailOverTests(SimpleTestCase):
    """A chat that failed is remembered; the client moves on or waits in the undelivered list."""

    def _item(self, **kw):
        from reminders import service

        item = service.ColdClient(member_id="m", contact_id=1, deal_id=9, channel="max", chat_id=7, decision="queued", contact_name="Ольга")
        item.save = mock.Mock()
        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = mock.Mock(member_id="m", b24_user_id=5)
        run.settings = mock.Mock(allowed_lines=[])
        run._safe_call = mock.Mock()
        run._notify = mock.Mock()
        run._deal_link = lambda item: "deal"
        run._pick_chat = mock.Mock(return_value=kw.get("alternative"))
        return run, item

    def test_another_messenger_is_queued_next(self):
        run, item = self._item(alternative={"CHAT_ID": "4", "channel": "telegram"})
        run._fail_over(item, "Неизвестная ошибка")
        self.assertEqual((item.decision, item.chat_id, item.channel), ("queued", 4, "telegram"))
        self.assertIn("MAX не доставил", item.note)

    def test_without_another_messenger_the_client_waits_for_the_admin(self):
        run, item = self._item(alternative=None)
        run._fail_over(item, "канал не настроен")
        self.assertEqual(item.decision, "undelivered")
        self.assertTrue(item.note.startswith("Не доставлено"))
        run._notify.assert_called_once()


class SendAsManagerTests(SimpleTestCase):
    """A reopened dialog belongs to the bot's operator until it is handed to the manager."""

    def _run(self, call):
        from reminders import service

        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = mock.Mock(member_id="m")
        patcher = mock.patch.object(service, "call", side_effect=call)
        patcher.start()
        self.addCleanup(patcher.stop)
        return run

    chat = {"CHAT_ID": "65705", "owner_type": "DEAL", "owner_id": 93115}

    def test_the_dialog_is_handed_over_when_the_manager_may_not_write(self):
        calls = []

        def call(account, method, params):
            calls.append(method)
            if method == "imopenlines.crm.message.add" and calls.count(method) == 1:
                raise RuntimeError("Вы не можете отправлять сообщения в указанный чат")
            return {}

        self._run(call)._send_as_manager(self.chat, 10137, "text")
        self.assertEqual(calls, ["imopenlines.crm.message.add", "imopenlines.operator.transfer", "imopenlines.crm.message.add"])

    def test_other_errors_are_raised_at_once(self):
        def call(account, method, params):
            raise RuntimeError("Портал недоступен")

        with self.assertRaises(RuntimeError):
            self._run(call)._send_as_manager(self.chat, 10137, "text")


class RunQueueTests(SimpleTestCase):
    """The send button starts a run per click, so runs can overlap."""

    def _run(self, locked=(), sent_today=0, limit=20, in_window=True, channels=None, whatsapp_sent=0, whatsapp_limit=10):
        from reminders import service

        channels = channels or {}
        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = mock.Mock(member_id="m")
        run.settings = mock.Mock(is_live=True, daily_limit=limit, whatsapp_daily_limit=whatsapp_limit, last_scan_at=None)
        run.now = timezone.now()
        run.result = service.RunResult()
        processed = []
        sent = {None: sent_today, "whatsapp": whatsapp_sent}

        def process(item):
            processed.append(item.pk)
            sent[None] += 1

            if item.channel == "whatsapp":
                sent["whatsapp"] += 1

            return mock.Mock()

        clients = mock.Mock()
        clients.filter.return_value.values_list.return_value = [1, 2, 3]
        clients.select_for_update.return_value.filter.side_effect = lambda due, pk: mock.Mock(
            first=lambda: None if pk in locked else mock.Mock(pk=pk, contact_id=pk, channel=channels.get(pk, "telegram")),
        )

        with mock.patch.object(service.ColdClient, "objects", clients), \
                mock.patch.object(service.transaction, "atomic"), \
                mock.patch.object(service, "in_send_window", return_value=in_window), \
                mock.patch.multiple(
                    run,
                    create=True,
                    scan=mock.Mock(),
                    _acted_recently=mock.Mock(return_value=False),
                    _sent_today=lambda channel=None: sent[channel],
                    _process_queued=process,
                    _apply_outcome=mock.Mock(),
                ):
            run.run()

        self.outside_window = run.result.outside_window
        return processed

    def test_client_locked_by_another_run_is_left_to_it(self):
        self.assertEqual(self._run(locked=(2,)), [1, 3])

    def test_stops_at_the_daily_limit(self):
        self.assertEqual(self._run(sent_today=19), [1])

    def test_nothing_is_sent_outside_the_window(self):
        self.assertEqual(self._run(in_window=False), [])
        self.assertTrue(self.outside_window)

    def test_whatsapp_has_its_own_share_and_the_others_go_on(self):
        channels = {1: "whatsapp", 2: "whatsapp", 3: "telegram"}
        self.assertEqual(self._run(channels=channels, whatsapp_limit=1), [1, 3])


class BotStateTests(SimpleTestCase):
    def _settings(self, live=True):
        return mock.Mock(
            is_live=live, mode="live" if live else "test", send_from=time(10, 0), send_to=time(19, 0), send_weekends=False,
            run_time=time(10, 0), daily_limit=20, last_run_date=None, last_scan_at=None,
        )

    def _at(self, day, hour):
        return timezone.make_aware(datetime(2026, 11, day, hour, 0))

    def test_each_reason_has_its_own_status(self):
        cases = [
            (self._settings(live=False), 0, 5, self._at(5, 12), "test"),
            (self._settings(), 0, 5, self._at(7, 12), "weekend"),
            (self._settings(), 0, 5, self._at(5, 8), "before_window"),
            (self._settings(), 0, 5, self._at(5, 21), "after_window"),
            (self._settings(), 0, 0, self._at(5, 12), "idle"),
            (self._settings(), 20, 5, self._at(5, 12), "limit"),
            (self._settings(), 3, 5, self._at(5, 12), "sending"),
        ]

        for settings, sent, queued, moment, expected in cases:
            with self.subTest(expected):
                self.assertEqual(bot_state(settings, sent, queued, moment)["status"], expected)

    def test_the_rest_of_the_limit_is_reported(self):
        state = bot_state(self._settings(), 7, 30, self._at(5, 12))
        self.assertEqual((state["daily_left"], state["finish_date"]), (13, "2026-11-06"))


class StaleFormTests(SimpleTestCase):
    settings = mock.Mock(revision=3)

    def test_a_form_loaded_before_the_last_save_is_stale(self):
        self.assertTrue(stale_form(self.settings, {"revision": 2}))

    def test_the_current_revision_and_an_old_client_without_one_pass(self):
        self.assertFalse(stale_form(self.settings, {"revision": 3}))
        self.assertFalse(stale_form(self.settings, {}))


class QueueFinishDateTests(SimpleTestCase):
    settings = mock.Mock(daily_limit=20, send_to=time(19, 0), send_weekends=False)

    def _at(self, day, hour):
        return timezone.make_aware(datetime(2026, 11, day, hour, 0))

    def test_today_takes_what_is_left_and_weekends_are_skipped(self):
        # Friday 6 Nov, 5 left today, 20 a day from Monday
        self.assertEqual(queue_finish_date(self.settings, 45, 5, self._at(6, 12)), "2026-11-10")

    def test_after_the_window_the_first_day_is_tomorrow(self):
        self.assertEqual(queue_finish_date(self.settings, 20, 20, self._at(5, 20)), "2026-11-06")

    def test_an_empty_queue_has_no_date(self):
        self.assertIsNone(queue_finish_date(self.settings, 0, 20, self._at(5, 12)))


class SendWindowTests(SimpleTestCase):
    settings = mock.Mock(send_from=time(10, 0), send_to=time(19, 0), send_weekends=False)

    def _at(self, day, hour, minute=0):
        return timezone.make_aware(datetime(2026, 11, day, hour, minute))

    def test_working_hours_include_both_ends(self):
        self.assertTrue(in_send_window(self.settings, self._at(9, 10)))
        self.assertTrue(in_send_window(self.settings, self._at(9, 19)))

    def test_evening_and_weekend_are_outside(self):
        self.assertFalse(in_send_window(self.settings, self._at(9, 19, 1)))
        self.assertFalse(in_send_window(self.settings, self._at(7, 12)))  # Saturday


class ClientRepliesTests(SimpleTestCase):
    since = timezone.make_aware(datetime(2026, 11, 7, 12, 0))
    dialog = {
        "users": [{"id": 1, "connector": False}, {"id": 13, "connector": True}],
        "messages": [
            {"author_id": 13, "date": "2026-11-07T12:30:00+03:00", "text": "Дорого [URL=http://x]тут[/URL]"},
            {"author_id": 1, "date": "2026-11-07T12:20:00+03:00", "text": "Ответ менеджера"},
            {"author_id": 0, "date": "2026-11-07T12:10:00+03:00", "text": "Системное"},
            {"author_id": 13, "date": "2026-11-07T12:05:00+03:00", "text": "Здравствуйте"},
            {"author_id": 13, "date": "2026-11-07T11:00:00+03:00", "text": "До напоминания"},
        ],
    }

    def test_only_the_clients_messages_after_the_reminder_oldest_first(self):
        self.assertEqual(client_replies(self.dialog, self.since), ["Здравствуйте", "Дорого тут"])

    def test_empty_dialog(self):
        self.assertEqual(client_replies({}, self.since), [])


class DeliveryErrorTests(SimpleTestCase):
    since = timezone.make_aware(datetime(2026, 11, 9, 14, 33))
    dialog = {
        "users": [{"id": 36679, "connector": True}],
        "messages": [
            {"id": 1, "author_id": 36679, "date": "2026-11-09T14:56:00+03:00", "text": "Добрый день, …\n\n=== SYSTEM WZ === Неизвестная ошибка. Попробуйте позже."},
            {"id": 2, "author_id": 36679, "date": "2026-11-09T15:10:00+03:00", "text": "Да, актуально"},
        ],
    }

    def test_wazzup_errors_are_not_replies(self):
        self.assertEqual(client_replies(self.dialog, self.since), ["Да, актуально"])

    def test_the_error_text_is_extracted(self):
        self.assertEqual(delivery_errors(self.dialog, self.since), ["Неизвестная ошибка. Попробуйте позже."])

    def test_old_errors_do_not_count(self):
        self.assertEqual(delivery_errors(self.dialog, timezone.make_aware(datetime(2026, 11, 9, 16, 0))), [])


class LostStageTests(SimpleTestCase):
    stages = [
        {"STATUS_ID": "C37:NEW", "SEMANTICS": None},
        {"STATUS_ID": "C37:WON", "SEMANTICS": "S"},
        {"STATUS_ID": "C37:APOLOGY", "SEMANTICS": "F"},
        {"STATUS_ID": "C37:LOSE", "SEMANTICS": "F"},
    ]

    def test_the_plain_lose_stage_wins_over_a_complaint(self):
        from reminders import service

        with mock.patch.object(service, "call", return_value=self.stages):
            self.assertEqual(lost_stage(None, "DEAL_STAGE_37"), "C37:LOSE")

    def test_a_funnel_without_failure_stages_has_none(self):
        from reminders import service

        with mock.patch.object(service, "call", return_value=self.stages[:2]):
            self.assertIsNone(lost_stage(None, "DEAL_STAGE_37"))


class StopReplyTests(SimpleTestCase):
    def test_refusals(self):
        for text in ("Уже не актуально", "неактуально, спасибо", "Не пишите мне", "Стоп", "уже купили в другом месте"):
            self.assertTrue(is_stop_reply(text), text)

    def test_ordinary_replies(self):
        for text in ("Да, актуально", "Пришлите расчёт", "Стоимость какая?"):
            self.assertFalse(is_stop_reply(text), text)

    def test_a_plain_refusal_is_final(self):
        for text in ("Уже не актуально", "Не интересует, спасибо", "Стоп"):
            self.assertTrue(is_final_refusal(text), text)

    def test_a_refusal_with_a_later_in_it_is_not(self):
        for text in ("Пока неактуально, напишите через месяц", "Сейчас не нужно, позже", "Не надо, перезвоните в январе", "Да, актуально"):
            self.assertFalse(is_final_refusal(text), text)


class ReplyRoutingTests(SimpleTestCase):
    def _record(self, handling, text="Да, пришлите расчёт", close_on_refusal=False, closed=True):
        from reminders import service

        run = service.ReminderRun.__new__(service.ReminderRun)
        run.account = mock.Mock(b24_user_id=1)
        run.settings = mock.Mock(replies_go_to_admin=handling == "admin", close_on_refusal=close_on_refusal)
        run.close_deal = mock.Mock(return_value=closed)
        item = mock.Mock(deal_id=5, manager_id=7, contact_name="Иван", deal_title="")

        with mock.patch.object(service, "call") as call:
            run._record_reply(item, [text])

        return [(args[0][1], args[0][2].get("USER_ID")) for args in call.call_args_list], item, run

    def test_straight_to_the_manager(self):
        calls, item, _ = self._record("manager")
        self.assertEqual(calls, [
            ("crm.timeline.comment.add", None),
            ("crm.activity.todo.add", None),
            ("im.notify.system.add", 7),
        ])
        item.save.assert_called()

    def test_the_admin_decides_first(self):
        calls, _, _ = self._record("admin")
        self.assertEqual(calls, [("crm.timeline.comment.add", None), ("im.notify.system.add", 1)])

    def test_a_refusal_gives_nobody_a_to_do(self):
        calls, item, run = self._record("manager", "Уже не актуально")
        self.assertEqual(calls, [("crm.timeline.comment.add", None), ("im.notify.system.add", 7)])
        self.assertEqual(item.decision, "excluded")
        run.close_deal.assert_not_called()

    def test_a_plain_refusal_closes_the_deal_when_allowed(self):
        calls, item, run = self._record("admin", "Уже не актуально", close_on_refusal=True)
        run.close_deal.assert_called_once_with(item, by_client=True)
        self.assertEqual(calls, [("crm.timeline.comment.add", None), ("im.notify.system.add", 7), ("im.notify.system.add", 1)])

    def test_a_not_now_waits_for_the_admin(self):
        calls, _, run = self._record("admin", "Пока неактуально, напишите через месяц", close_on_refusal=True)
        run.close_deal.assert_not_called()
        self.assertEqual(calls, [("crm.timeline.comment.add", None), ("im.notify.system.add", 1)])

    def test_a_failed_closing_falls_back_to_the_refusal_flow(self):
        calls, item, _ = self._record("manager", "Не интересует", close_on_refusal=True, closed=False)
        self.assertEqual(calls, [("crm.timeline.comment.add", None), ("im.notify.system.add", 7)])
        self.assertEqual(item.decision, "excluded")


class DeadChatTests(SimpleTestCase):
    users = [{"id": 10, "connector": True}, {"id": 1, "connector": False}]
    error = {"id": 2, "author_id": 10, "text": "=== SYSTEM WZ === Неизвестная ошибка"}

    def test_errors_and_not_a_word_from_the_client(self):
        messages = [{"id": 1, "author_id": 1, "text": "Добрый день"}, self.error]
        self.assertTrue(is_dead_chat({"messages": messages, "users": self.users}))

    def test_the_consent_text_is_not_the_client(self):
        messages = [{"id": 1, "author_id": 10, "text": "Продолжая общение в этом чате, вы соглашаетесь"}, self.error]
        self.assertTrue(is_dead_chat({"messages": messages, "users": self.users}))

    def test_the_client_wrote_once(self):
        messages = [{"id": 1, "author_id": 10, "text": "Здравствуйте"}, self.error]
        self.assertFalse(is_dead_chat({"messages": messages, "users": self.users}))

    def test_a_quiet_chat_without_errors_is_fine(self):
        messages = [{"id": 1, "author_id": 1, "text": "Добрый день"}]
        self.assertFalse(is_dead_chat({"messages": messages, "users": self.users}))


class ShortResultTests(SimpleTestCase):
    def test_delivered(self):
        self.assertEqual(short_result("sent"), "Доставлено")
        self.assertEqual(short_result("sent", replied=True), "Доставлено, клиент ответил")
        self.assertEqual(short_result("sent", channel="max", failed_channel="whatsapp"), "Доставлено через MAX, WhatsApp отказал")

    def test_not_delivered(self):
        self.assertEqual(
            short_result("error", "Не доставлено (Wazzup): Неизвестная ошибка. Попробуйте отправить позже.", "max"),
            "Не доставлено: MAX отклонил сообщение",
        )
        self.assertEqual(
            short_result("error", "Не доставлено: Вы не можете отправить сообщение, т.к. канал коммуникации не настроен.", "whatsapp"),
            "Не доставлено: старый чат, канал отключён",
        )
        self.assertEqual(
            short_result("skipped", "Чат не работает: клиент ни разу не писал в MAX, мессенджер возвращал ошибки", "max"),
            "Не доставлено: у клиента нет MAX на этом номере",
        )

    def test_nothing_to_say_about_an_unknown_skip(self):
        self.assertEqual(short_result("skipped", "Нет ответственного менеджера"), "")
