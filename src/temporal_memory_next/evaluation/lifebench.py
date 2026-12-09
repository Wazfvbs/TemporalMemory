"""Build a chronological LifeBench 2.0 replay and a separate offline answer key."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from heapq import merge
import json
from pathlib import Path
import re

from .lifebench_audit import audit_lifebench_run

__all__ = ["MODES", "build_lifebench_plan", "audit_lifebench_run"]

MODES = ("daily_overview", "notes_and_chats", "daily_events", "all_phone_data")
# All LifeBench 2.0 dates use modern Shanghai civil time, including on Windows
# installations without an IANA timezone database.
_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")


def _load(folder, filename):
    with (folder / filename).open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def _end_of_day(day):
    return datetime.combine(day, time.max, _SHANGHAI)


def _timestamp(value):
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return _end_of_day(date.fromisoformat(value))
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=_SHANGHAI)
    return stamp.astimezone(_SHANGHAI)


def _event_end(intervals):
    # The distributed data represents intervals as a list of "start至end".
    interval = intervals[-1] if isinstance(intervals, list) else intervals
    start, separator, end = interval.rpartition("至")
    # Some overnight entries explicitly use extended hours such as 26:15.
    extended = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ T](2[4-9]|[34]\d)(:\d{2}:\d{2})", end.strip())
    if extended:
        day, hour, clock_tail = extended.groups()
        return _timestamp(day + " 00" + clock_tail) + timedelta(hours=int(hour))
    stamp = _timestamp(end)
    if separator:
        began = _timestamp(start)
        if stamp.date() == began.date() and stamp < began:
            # Overnight events occasionally repeat the start date on the end clock.
            stamp += timedelta(days=1)
    return stamp


def _chat_lines(turns):
    if isinstance(turns, list):
        for turn in turns:
            yield from _chat_lines(turn)
        return
    for role, label in (("user", "用户"), ("assistant", "助手")):
        if turns.get("role") == role:
            yield f"{label}：{turns['content']}"
        elif role in turns:
            message = turns[role]
            text = message["content"] if isinstance(message, dict) else message
            if text:
                yield f"{label}：{text}"
    # A few conversations nest the next numbered turn inside its predecessor.
    numbered = [(int(key.split()[1]), turn) for key, turn in turns.items()
                if re.fullmatch(r"turn\s+\d+", key)]
    for _, turn in sorted(numbered, key=lambda item: item[0]):
        yield from _chat_lines(turn)


# Only these fields belong in the online record. The phone files also carry
# internal event links and, for contacts, identifiers unrelated to the replay.
_PHONE_FIELDS = {
    "calendar": (("标题", "title"), ("设置时间", "datetime"), ("开始时间", "start_time"),
                 ("结束时间", "end_time"), ("描述", "description")),
    "call": (("联系人", "contactName"), ("电话号码", "phoneNumber"), ("呼叫类型", "call_type"),
             ("开始时间", "datetime"), ("结束时间", "datetime_end"), ("通话结果", "call_result")),
    "sms": (("时间", "datetime"), ("短信类型", "message_type"), ("联系人", "contactName"),
            ("电话号码", "phoneNumber"), ("短信内容", "message_content")),
    "photo": (("时间", "datetime"), ("标题", "title"), ("地址", "location"), ("说明", "caption"),
              ("识别文字", "ocrText"), ("图片标签", "imageTag")),
    "push": (("时间", "datetime"), ("来源", "source"), ("标题", "title"),
             ("内容", "content"), ("推送状态", "push_status")),
    "contact": (("姓名", "name"), ("关系", "relation"), ("性别", "gender"), ("昵称", "nickname"),
                ("电话号码", "phoneNumber"), ("个人邮箱", "personalEmail"), ("工作邮箱", "workEmail")),
}


def _phone_text(kind, row):
    if kind == "fitness_health":
        summary = row.get("summarized_info")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(f"missing summarized_info for fitness_health on {row['日期']}")
        return f"健康总结（{row['日期']}）：{summary}"
    if kind == "call":
        row = {**row, "call_type": {0: "来电", 1: "去电"}.get(row.get("direction"), "通话")}
    if kind == "photo":
        location = row.get("location")
        if isinstance(location, dict):
            address = ("province", "city", "district", "streetName", "streetNumber", "poi")
            location = "".join(str(location[key]) for key in address if location.get(key))
        tags = row.get("imageTag")
        if isinstance(tags, list):
            tags = "、".join(tag for tag in tags if tag.strip())
        ocr = row.get("ocrText")
        row = {**row, "location": location, "imageTag": tags,
               "ocrText": None if str(ocr).strip() == "无" else ocr}
    return "\n".join(f"{label}：{row[field]}" for label, field in _PHONE_FIELDS[kind]
                     if row.get(field) is not None and str(row[field]).strip())


def _additional_phone_sources(folder, start, end):
    for kind in (*_PHONE_FIELDS, "fitness_health"):
        for i, row in enumerate(_load(folder, f"phone_data/{kind}.json"), 1):
            if kind == "contact":
                stamp = datetime.combine(start, time.min, _SHANGHAI)
            elif kind == "fitness_health":
                stamp = _timestamp(row["日期"])
            elif kind == "calendar":
                stamp = _timestamp(row.get("datetime") or row["start_time"])
            else:
                stamp = _timestamp(row["datetime"])
            if start <= stamp.date() <= end:
                prefix = "health" if kind == "fitness_health" else kind
                yield stamp, kind, f"{prefix}-{row.get('phone_id', i)}", _phone_text(kind, row)


def _sources(folder, mode, start, end):
    if mode == "daily_overview":
        draft = _load(folder, "daily_draft.json")
        days = (day for month in draft.values() for day in month) if isinstance(draft, dict) else draft
        counts = Counter()
        for row in days:
            day = date.fromisoformat(row["date"])
            counts[day] += 1
            sid = f"overview-{day}" if counts[day] == 1 else f"overview-{day}-{counts[day]}"
            yield _end_of_day(day), mode, sid, row["daily_overview"]
    elif mode in ("notes_and_chats", "all_phone_data"):
        for i, row in enumerate(_load(folder, "phone_data/note.json"), 1):
            text = f"标题：{row['title']}\n时间：{row['datetime']}\n内容：{row['content']}"
            yield _timestamp(row["datetime"]), "note", f"note-{row.get('phone_id', i)}", text
        for i, row in enumerate(_load(folder, "phone_data/agent_chat.json"), 1):
            text = "\n".join(_chat_lines(row["conversation"]))
            if not text:
                raise ValueError(f"empty conversation at agent_chat.json row {i}")
            yield _timestamp(row["date"]), "agent_chat", f"chat-{row.get('phone_id', i)}", text
        if mode == "all_phone_data":
            yield from _additional_phone_sources(folder, start, end)
    else:
        for i, row in enumerate(_load(folder, "daily_event.json"), 1):
            text = f"事件：{row['name']}\n地点：{row['location']}\n描述：{row['description']}"
            yield _event_end(row["date"]), "daily_event", f"event-{row.get('event_id', i)}", text


def _write(stamp, kind, source_id, text):
    return {"op": "write", "source_id": source_id, "source_kind": kind, "text": text,
            "message_at": stamp.isoformat(), "known_at": stamp.isoformat()}


def build_lifebench_plan(person_dir: str | Path, start_date: str | date, end_date: str | date,
                         mode: str = "daily_overview", *, include_persona_alias: bool = True
                         ) -> tuple[dict, list[dict]]:
    """Return a JSON-ready online plan and an answer key keyed by original QA row.

    Each query sees all input through the end of its local day. Sources after
    the final question are still replayed up to the inclusive window end.
    """
    if mode not in MODES:
        raise ValueError(f"invalid LifeBench mode: {mode}")
    folder = Path(person_dir)
    start = date.fromisoformat(str(start_date))
    end = date.fromisoformat(str(end_date))
    if end < start:
        raise ValueError("end date precedes start date")

    sources = sorted((row for row in _sources(folder, mode, start, end) if start <= row[0].date() <= end),
                     key=lambda row: row[:3])
    writes = [_write(*row) for row in sources]
    if include_persona_alias:
        name = _load(folder, "persona.json")["name"].strip()
        if not name:
            raise ValueError("empty persona name")
        writes.insert(0, _write(datetime.combine(start, time.min, _SHANGHAI), "persona_self_alias",
                                "persona-self-alias", f"我是{name}。"))
    if len({row["source_id"] for row in writes}) != len(writes):
        raise ValueError("duplicate LifeBench source id")

    questions = []
    for i, row in enumerate(_load(folder, "QA_all/QA.json"), 1):
        ask_day = _timestamp(row["ask_time"]).date()
        if start <= ask_day <= end:
            questions.append((ask_day, str(row.get("question_id", f"qa-{i:04d}")), row))
    if len({qid for _, qid, _ in questions}) != len(questions):
        raise ValueError("duplicate LifeBench question id")
    asks, references = [], []
    for day, qid, row in sorted(questions, key=lambda item: item[0]):
        cutoff = _end_of_day(day).isoformat()
        asks.append({"op": "ask", "question_id": qid, "question": row["question"],
                     "reference_at": cutoff, "known_as_of": cutoff})
        references.append({"question_id": qid, "question_type": list(row.get("question_type") or ()),
                           **{k: row[k] for k in
                          ("question", "ask_time", "answer", "score_points", "required_events_id")}})
    # merge is stable: the left input's writes win every tie at a cutoff.
    operations = list(merge(writes, asks, key=lambda op: op.get("known_at") or op["known_as_of"]))
    return {"person": folder.name, "mode": mode, "timezone": "Asia/Shanghai", "start_date": str(start),
            "end_date": str(end), "operations": operations}, references
