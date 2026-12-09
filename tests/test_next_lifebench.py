"""Normalized replay plans use only the source and question sides of LifeBench."""

import json

import pytest

from temporal_memory_next.evaluation.lifebench import build_lifebench_plan


def put(root, name, data):
    path = root / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def question(day, text):
    return {"ask_time": day, "question": text, "answer": "仅离线参考",
            "score_points": [{"description": "仅离线打分项", "score": 2.5}],
            "required_events_id": ["仅离线事件"], "evidence": [{"hidden": "仅离线证据"}]}


@pytest.fixture
def person(tmp_path):
    path = tmp_path / "testperson"
    put(path, "persona.json", {"name": "冯浩然", "private": "不可写入的人设字段"})
    put(path, "QA_all/QA.json", [
        question("2025-01-04", "窗口外"),
        question("2025-01-02", "第二天的原题"),
        {**question("2025-01-01 08:00:00", "第一天的原题"), "question_type": ["Single_hop", "Temporal"]},
        question("2025-01-02", "第二天的另一道题"),
    ])
    return path


def overview(day, text):
    return {"date": day, "daily_overview": text, "events": [{"name": "不可写入的事件字段"}]}


def test_overviews_have_stable_ids_closed_window_and_ground_truth_is_detached(person):
    put(person, "daily_draft.json", {
        "2025-01": [overview("2025-01-03", "最后一篇"), overview("2025-01-01", "第一篇"),
                    overview("2025-01-01", "同日另一篇"), overview("2025-01-04", "越界")],
        "2024-12": [overview("2024-12-31", "窗口之前")],
    })
    plan, refs = build_lifebench_plan(person, "2025-01-01", "2025-01-03")
    ops = plan["operations"]
    assert [op["op"] for op in ops] == ["write", "write", "write", "ask", "ask", "ask", "write"]
    assert ops[0] == {
        "op": "write", "source_kind": "persona_self_alias", "source_id": "persona-self-alias",
        "text": "我是冯浩然。", "known_at": "2025-01-01T00:00:00+08:00",
        "message_at": "2025-01-01T00:00:00+08:00",
    }
    assert [op["text"] for op in ops if op["op"] == "write"][1:] == ["第一篇", "同日另一篇", "最后一篇"]
    cutoff = "2025-01-01T23:59:59.999999+08:00"
    assert ops[1]["known_at"] == ops[1]["message_at"] == ops[2]["known_at"] == cutoff
    assert ops[1]["source_id"] != ops[2]["source_id"]
    assert ops[3]["reference_at"] == ops[3]["known_as_of"] == cutoff
    assert ops[4]["reference_at"] == ops[5]["known_as_of"] == "2025-01-02T23:59:59.999999+08:00"
    assert [r["question_id"] for r in refs] == ["qa-0003", "qa-0002", "qa-0004"]
    assert [r["question"] for r in refs] == [op["question"] for op in ops if op["op"] == "ask"]
    assert refs[0]["ask_time"] == "2025-01-01 08:00:00"
    assert refs[0]["answer"] == "仅离线参考"
    assert refs[0]["score_points"] == [{"description": "仅离线打分项", "score": 2.5}]
    assert refs[0]["required_events_id"] == ["仅离线事件"]
    assert [ref["question_type"] for ref in refs] == [["Single_hop", "Temporal"], [], []]
    wire = json.dumps(plan, ensure_ascii=False)
    for forbidden in ("仅离线", "不可写入", '"answer"', "score_points", "required_events_id",
                      "question_type", "Single_hop", "Temporal", "窗口之前", "越界"):
        assert forbidden not in wire

    narrow, narrow_refs = build_lifebench_plan(person, "2025-01-02", "2025-01-02", include_persona_alias=False)
    assert narrow["operations"] == ops[4:6]
    assert narrow_refs == refs[1:]


def test_phone_replay_preserves_speaker_order_and_sorts_by_time_kind_and_id(person):
    same_time = "2025-01-01 05:30:00"
    put(person, "phone_data/note.json", [
        {"phone_id": i, "title": f"标题{i}", "content": f"正文{i}", "datetime": same_time}
        for i in (3, 1)
    ])
    first_turn = {"user": {"content": "轮一问"}, "assistant": {"content": "轮一答"}}
    second_turn = {"user": {"content": "轮二问"}, "assistant": {"content": "轮二答"}}
    put(person, "phone_data/agent_chat.json", [
        {"phone_id": 1, "date": "2025-01-02", "conversation": {"turn 1": first_turn}},
        {"phone_id": 0, "date": same_time, "conversation": {"turn 2": second_turn, "turn 1": first_turn}},
        {"phone_id": 9, "date": "2024-12-31T16:00:00Z", "conversation": {"turn 1": first_turn}},
    ])
    plan, _ = build_lifebench_plan(person, "2025-01-01", "2025-01-02", "notes_and_chats")
    ops = plan["operations"]
    assert [op.get("source_id", op.get("question_id")) for op in ops] == [
        "persona-self-alias", "chat-9", "chat-0", "note-1", "note-3", "qa-0003", "chat-1", "qa-0002", "qa-0004",
    ]
    assert ops[0]["known_at"] == ops[1]["known_at"] == "2025-01-01T00:00:00+08:00"
    assert ops[2]["text"].splitlines() == ["用户：轮一问", "助手：轮一答", "用户：轮二问", "助手：轮二答"]
    assert ops[3]["text"].splitlines() == ["标题：标题1", "时间：" + same_time, "内容：正文1"]
    assert ops[6]["known_at"] == ops[7]["known_as_of"] == "2025-01-02T23:59:59.999999+08:00"


def test_event_visibility_uses_final_interval_and_keeps_overnight_evidence_on_ending_day(person):
    def event(key, intervals):
        return {"event_id": key, "name": "巡检", "location": "中心医院", "description": "给设备拍照",
                "date": intervals}

    put(person, "daily_event.json", [
        event("multi", ["2025-01-01 08:00:00至2025-01-01 09:00:00",
                        "2025-01-02 11:00:00至2025-01-02 17:00:00"]),
        event("late", ["2025-01-01 23:00:00至2025-01-01 26:15:00"]),
        event("night", ["2025-01-01 23:00:00至2025-01-01 00:30:00"]),
        event("only-date", "2025-01-01"),
        event("outside", ["2024-12-31"]),
    ])
    plan, _ = build_lifebench_plan(person, "2025-01-01", "2025-01-02", "daily_events", include_persona_alias=False)
    ops = plan["operations"]
    assert [op.get("source_id", op.get("question_id")) for op in ops] == [
        "event-only-date", "qa-0003", "event-night", "event-late", "event-multi", "qa-0002", "qa-0004",
    ]
    assert ops[0]["text"].splitlines() == ["事件：巡检", "地点：中心医院", "描述：给设备拍照"]
    assert [op["known_at"] for op in ops if op["op"] == "write"] == [
        "2025-01-01T23:59:59.999999+08:00", "2025-01-02T00:30:00+08:00",
        "2025-01-02T02:15:00+08:00", "2025-01-02T17:00:00+08:00",
    ]


def test_empty_qa_window_writes_all_sources_and_disabled_alias_needs_no_persona(tmp_path):
    put(tmp_path, "QA_all/QA.json", [])
    put(tmp_path, "daily_draft.json", {"2025-01": [overview("2025-01-01", "新年")]})
    plan, refs = build_lifebench_plan(tmp_path, "2025-01-01", "2025-01-01", include_persona_alias=False)
    assert not refs
    assert [op["text"] for op in plan["operations"]] == ["新年"]
    with pytest.raises(ValueError, match="end date precedes"):
        build_lifebench_plan(tmp_path, "2025-01-02", "2025-01-01")


@pytest.fixture
def phone_data(person):
    stamp = "2025-01-01 10:15:00"
    rows = {
        "note": {"datetime": stamp, "title": "清单", "content": "整理书架"},
        "agent_chat": {"date": stamp, "conversation": [{"user": "如何分类？", "assistant": "按作者排列。"}]},
        "calendar": {"datetime": stamp, "title": "参观", "start_time": "2025-01-09 08:00:00",
                     "end_time": "2025-01-09 09:30:00", "description": "展览开幕"},
        "call": {"datetime": stamp, "contactName": "小何", "phoneNumber": "010-001",
                 "direction": 0, "datetime_end": "2025-01-01 10:26:20", "call_result": "接通"},
        "sms": {"datetime": stamp, "message_type": "发送", "contactName": "小王",
                "phoneNumber": "010-002", "message_content": "周五见面"},
        "photo": {"datetime": stamp, "title": "展览入口", "location": {"province": "浙江省", "city": "杭州市",
                  "district": "拱墅区", "streetName": "馆前路", "streetNumber": "1号", "poi": "市美术馆"},
                  "caption": "入口合照", "ocrText": "美术馆开放时间", "imageTag": ["展览", "合影"]},
        "push": {"datetime": stamp, "source": "天气", "title": "温度提醒", "content": "记得带外套",
                 "push_status": "已读"},
        "fitness_health": {"日期": "2025-01-02", "summarized_info": "快走半小时", "日常活动": "不应输出"},
        "contact": {"name": "何晓", "relation": "同事", "gender": "女", "nickname": "小何",
                    "phoneNumber": "010-001", "personalEmail": "he@example.com",
                    "workEmail": "he@work.example", "idNumber": "不应输出"},
    }
    for kind, row in rows.items():
        entry = {**row, "phone_id": 0, "event_id": "不应输出"}
        entries = [entry]
        if kind != "contact":
            date_key = {"agent_chat": "date", "fitness_health": "日期"}.get(kind, "datetime")
            entries.extend({**entry, "phone_id": i, date_key: day} for i, day in
                           [(5, "2025-01-03"), (6, "2024-12-31")])
        put(person, f"phone_data/{kind}.json", entries)
    return person


def test_all_phone_data_formats_nine_sources_with_closed_window_and_stable_ids(phone_data):
    plan, refs = build_lifebench_plan(phone_data, "2025-01-01", "2025-01-02", "all_phone_data")
    writes = [op for op in plan["operations"] if op["op"] == "write"]
    assert plan["operations"][0]["source_id"] == "persona-self-alias"
    assert [(s["source_id"], s["source_kind"]) for s in writes[1:]] == [
        ("contact-0", "contact"), ("chat-0", "agent_chat"), ("calendar-0", "calendar"), ("call-0", "call"),
        ("note-0", "note"), ("photo-0", "photo"), ("push-0", "push"), ("sms-0", "sms"),
        ("health-0", "fitness_health"),
    ]
    assert all(s["known_at"] == s["message_at"] for s in writes)
    assert writes[1]["known_at"] == "2025-01-01T00:00:00+08:00"
    assert {s["known_at"] for s in writes[2:-1]} == {"2025-01-01T10:15:00+08:00"}
    assert writes[-1]["known_at"] == "2025-01-02T23:59:59.999999+08:00"
    assert writes[1:] == sorted(writes[1:], key=lambda s: (s["known_at"], s["source_kind"], s["source_id"]))
    texts = {s["source_kind"]: s["text"] for s in writes}
    fields = {
        "contact": ["何晓", "同事", "女", "小何", "010-001", "he@example.com", "he@work.example"],
        "calendar": ["参观", "2025-01-01 10:15:00", "2025-01-09 08:00:00", "2025-01-09 09:30:00", "展览开幕"],
        "call": ["小何", "010-001", "来电", "2025-01-01 10:15:00", "2025-01-01 10:26:20", "接通"],
        "sms": ["2025-01-01 10:15:00", "发送", "小王", "010-002", "周五见面"],
        "photo": ["2025-01-01 10:15:00", "展览入口", "浙江省杭州市拱墅区馆前路1号市美术馆",
                  "入口合照", "美术馆开放时间", "展览", "合影"],
        "push": ["2025-01-01 10:15:00", "天气", "温度提醒", "记得带外套", "已读"],
    }
    for kind, expected in fields.items():
        assert all(value in texts[kind] for value in expected)
    assert texts["fitness_health"] == "健康总结（2025-01-02）：快走半小时"
    previous, previous_refs = build_lifebench_plan(phone_data, "2025-01-01", "2025-01-02", "notes_and_chats")
    assert [op for op in previous["operations"] if op.get("source_kind") in ("note", "agent_chat")] == [
        op for op in writes if op["source_kind"] in ("note", "agent_chat")]
    assert refs == previous_refs
    wire = json.dumps(plan, ensure_ascii=False)
    for forbidden in ("仅离线", "不应输出", "question_type", '"answer"', "score_points", "required_events_id"):
        assert forbidden not in wire


def test_phone_data_fallback_calendar_stamp_and_optional_photo_text(phone_data):
    put(phone_data, "phone_data/calendar.json", [{"title": "补录", "start_time": "2025-01-02 13:00:00"}])
    put(phone_data, "phone_data/photo.json", [{"datetime": "2025-01-01", "location": "火车站南广场",
                                               "ocrText": "无", "imageTag": []}])
    plan, _ = build_lifebench_plan(phone_data, "2025-01-01", "2025-01-02", "all_phone_data")
    by_id = {s["source_id"]: s for s in plan["operations"] if s["op"] == "write"}
    assert by_id["calendar-1"]["known_at"] == "2025-01-02T13:00:00+08:00"
    assert by_id["photo-1"]["text"].splitlines() == ["时间：2025-01-01", "地址：火车站南广场"]


@pytest.mark.parametrize("summary", [{}, {"summarized_info": "  "}])
def test_all_phone_data_requires_health_summary(phone_data, summary):
    put(phone_data, "phone_data/fitness_health.json", [{"日期": "2025-01-01", **summary}])
    with pytest.raises(ValueError, match="summarized_info"):
        build_lifebench_plan(phone_data, "2025-01-01", "2025-01-02", "all_phone_data")
