"""Offline relation checks and independent raw S contract projections."""

from copy import deepcopy
import hashlib
import json

import pytest
from scripts.check_next_metamorphic import CORPUS, RELATIONS, Trial, reference_case, seed_path
from temporal_memory_next.semantic.prompts import (
    PROMPT_VERSION, TASK_INSTRUCTIONS, V3_TASK_INSTRUCTIONS, V31_TASK_INSTRUCTIONS,
    V4_TASK_INSTRUCTIONS, V41_TASK_INSTRUCTIONS, V42_TASK_INSTRUCTIONS, V43_TASK_INSTRUCTIONS,
    V44_TASK_INSTRUCTIONS, V45_TASK_INSTRUCTIONS, V46_TASK_INSTRUCTIONS, V47_TASK_INSTRUCTIONS,
    V48_TASK_INSTRUCTIONS, V49_TASK_INSTRUCTIONS, V410_TASK_INSTRUCTIONS, V411_TASK_INSTRUCTIONS,
    V412_TASK_INSTRUCTIONS, V413_TASK_INSTRUCTIONS, build_messages,
)


CORPUS_ROWS = json.loads(CORPUS.read_text(encoding="utf-8"))["records"]


@pytest.mark.parametrize("case", RELATIONS)
def test_metamorphic_relation(case, tmp_path):
    assert RELATIONS[case](tmp_path)


@pytest.mark.parametrize("row", CORPUS_ROWS, ids=lambda row: row["case_id"])
def test_draft_semantic_reference(row):
    assert reference_case(row)


def test_reference_evaluator_detects_lost_duty_and_missing_schema_rejection():
    row = deepcopy(next(row for row in CORPUS_ROWS if row["case_id"] == "responsibilities"))
    row["reference_response"]["assertions"].pop()
    with pytest.raises(AssertionError, match="length"):
        reference_case(row)
    invalid = deepcopy(next(row for row in CORPUS_ROWS if row["case_id"] == "null-context"))
    invalid["reference_response"]["assertions"][0]["content"]["context"] = {}
    with pytest.raises(AssertionError, match="unexpectedly accepted"):
        reference_case(invalid)


def test_historical_prompt_text_and_protocol_pair_are_preserved():
    def digest(prompts):
        data = json.dumps(prompts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    assert digest(V3_TASK_INSTRUCTIONS) == "4ffac07caa8d24c71335591b9028ae4b9c3d2b4053b35c531764c3a0bba6613a"
    assert digest(V31_TASK_INSTRUCTIONS) == "5509e7e035a9931951e91ffe039fe0c88a2e3aa3e4a82fa8ee979065243e4956"
    assert digest(V4_TASK_INSTRUCTIONS) == "316428219e3b9ec3f3d9327267ebfda5ebb78e36af13d612a558e4af28da926f"
    assert digest(V41_TASK_INSTRUCTIONS) == "f681a2ab5ae64671f2da961818ec3df0cb505aace0ac1b03ef7af2e58d5ff85e"
    assert digest(V42_TASK_INSTRUCTIONS) == "20c8f1f4eca3cb71e095fe86ccee39cfe5b8ea653ed2ef65639b72757156d0ce"
    assert digest(V43_TASK_INSTRUCTIONS) == "4691cbd0bee1c4b6486e58ef0a6fc37b137d3303f28071125b0159c5ff00cf43"
    assert digest(V44_TASK_INSTRUCTIONS) == "940b30c14ce942911ef1a7557342b67f7767fd5bf0470484d6c98b4440befdd8"
    assert digest(V45_TASK_INSTRUCTIONS) == "ed84f9e3777d4f042350cca184a6a5f2e5119379537fad418829729da37c8e88"
    assert digest(V46_TASK_INSTRUCTIONS) == "d1b87c14d394f8103748bf6a2086b25fcd07ba699ab753aa30ca77377c1ee540"
    assert digest(V47_TASK_INSTRUCTIONS) == "da52ce73f0302cd59587e818e472c5e2123accbb18d02b1f7d8428872c3039bd"
    assert digest(V48_TASK_INSTRUCTIONS) == "a9d6dd5b8eb212256a1013deb6cd2c467f76d7209e5091165bf27c680b8ea7f2"
    assert digest(V49_TASK_INSTRUCTIONS) == "f65683053cc3c3271aa221caade2aedcb39d91fa26ca5dc391ca970f0810c7af"
    assert digest(V410_TASK_INSTRUCTIONS) == "4b2886352d3dc0f6aa46b81ea07cf4e77bd14071f80a8c12af15cc5493e4c832"
    assert digest(V411_TASK_INSTRUCTIONS) == "a60ed41d43c37599d99560f3f2f6539e5f0edd893f57b8b55cf1efb462514716"
    assert digest(V412_TASK_INSTRUCTIONS) == "48ec6695bb85c451a24c2c42d7557f9642933ed9bb16c8a5cfe4b551a0bca881"
    assert digest(V413_TASK_INSTRUCTIONS) == "da0bbc64e1dbf51178c5a75e60a65d9a73914f7b1904738910029d72e58c8d77"
    for protocol, version, prompts in (
        ("next-semantic-v3", "next-semantic-prompts-v3", V3_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v3.1", V31_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4", V4_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.1", V41_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.2", V42_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.3", V43_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.4", V44_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.5", V45_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.6", V46_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.7", V47_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.8", V48_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.9", V49_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.10", V410_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.11", V411_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.12", V412_TASK_INSTRUCTIONS),
        ("next-semantic-v4", "next-semantic-prompts-v4.13", V413_TASK_INSTRUCTIONS),
    ):
        for task, text in prompts.items():
            system = build_messages(protocol, task, {}, {}, prompt_version=version)[0]["content"]
            assert system.startswith("\n".join([protocol, version, text]) + "\n")
    assert PROMPT_VERSION == "next-semantic-prompts-v4.14"
    assert {task for task, body in V41_TASK_INSTRUCTIONS.items() if body != V4_TASK_INSTRUCTIONS[task]} == {
        "interpret", "bind",
    }
    assert {task for task, body in V42_TASK_INSTRUCTIONS.items() if body != V41_TASK_INSTRUCTIONS[task]} == {
        "bind", "answer",
    }
    assert {task for task, body in V43_TASK_INSTRUCTIONS.items() if body != V42_TASK_INSTRUCTIONS[task]} == {
        "interpret", "answer",
    }
    assert {task for task, body in V44_TASK_INSTRUCTIONS.items() if body != V43_TASK_INSTRUCTIONS[task]} == {
        "extract", "bind", "answer",
    }
    assert {task for task, body in V45_TASK_INSTRUCTIONS.items() if body != V44_TASK_INSTRUCTIONS[task]} == {
        "extract", "compare", "bind", "answer",
    }
    assert {task for task, body in V46_TASK_INSTRUCTIONS.items() if body != V45_TASK_INSTRUCTIONS[task]} == {
        "bind", "answer",
    }
    assert {task for task, body in V47_TASK_INSTRUCTIONS.items() if body != V46_TASK_INSTRUCTIONS[task]} == {
        "extract", "compare", "bind",
    }
    assert {task for task, body in V48_TASK_INSTRUCTIONS.items() if body != V47_TASK_INSTRUCTIONS[task]} == {"answer"}
    assert {task for task, body in V49_TASK_INSTRUCTIONS.items() if body != V48_TASK_INSTRUCTIONS[task]} == {
        "extract", "compare",
    }
    assert {task for task, body in V410_TASK_INSTRUCTIONS.items() if body != V49_TASK_INSTRUCTIONS[task]} == {
        "interpret", "bind", "answer",
    }
    assert {task for task, body in V411_TASK_INSTRUCTIONS.items() if body != V410_TASK_INSTRUCTIONS[task]} == {
        "extract", "interpret", "bind", "answer",
    }
    assert {task for task, body in V412_TASK_INSTRUCTIONS.items() if body != V411_TASK_INSTRUCTIONS[task]} == {
        "compare", "bind", "answer",
    }
    assert {task for task, body in V413_TASK_INSTRUCTIONS.items() if body != V412_TASK_INSTRUCTIONS[task]} == {
        "bind", "answer",
    }
    assert {task for task, body in TASK_INSTRUCTIONS.items() if body != V413_TASK_INSTRUCTIONS[task]} == {
        "bind", "answer",
    }
    with pytest.raises(ValueError, match="unknown_semantic_prompt_protocol_pair"):
        build_messages("next-semantic-v3", "extract", {}, {}, prompt_version=PROMPT_VERSION)


def test_bind_states_the_current_pool_size_without_changing_archived_prompts():
    inputs = {"candidates": [{"version_id": "c_kmrx"}, {"version_id": "c_amry"}]}
    for version in ("next-semantic-prompts-v4.13", PROMPT_VERSION):
        system = build_messages("next-semantic-v4", "bind", {}, inputs, prompt_version=version)[0]["content"]
        assert "本轮可见候选共 2 条" in system and "数字编号示例在本轮无效" in system
    archived = build_messages("next-semantic-v4", "bind", {}, inputs,
                              prompt_version="next-semantic-prompts-v4.12")[0]["content"]
    assert "本轮可见候选共" not in archived


def test_answer_system_prompt_is_static_and_specifies_json_escaping_and_order():
    first = build_messages("next-semantic-v4", "answer", {}, {"context": {"facts": []}})[0]
    second = build_messages("next-semantic-v4", "answer", {}, {"context": {"facts": [{"current_version_id": "f1"}]}})[0]
    assert first == second
    assert '{"version_citations":["f1","f2"],"text":"..."}' in first["content"]
    assert r"换行一律使用转义符 \n" in first["content"]


def test_messages_use_compact_json_and_preserve_spaces_in_values():
    system, user = build_messages("next-semantic-v4", "bind", {"type": "object"},
                                  {"question": "日语 初级", "ids": ["c1", "c2"]})
    assert system["content"].splitlines()[-1] == '{"type":"object"}'
    assert user["content"] == '{"question":"日语 初级","ids":["c1","c2"]}'


def test_default_query_prompts_reserve_exact_types_for_explicit_object_nouns():
    interpret = build_messages("next-semantic-v4", "interpret", {}, {})[0]["content"]
    assert "单一具体类别名词明确限定所问对象" in interpret
    assert "令 object_type=null" in interpret
    assert "“我喜欢吃什么”用 relation=喜欢吃" in interpret
    assert "“我用什么”用 relation=使用" in interpret
    assert "“什么水果”用 fruit" in interpret
    assert "“什么编程语言”用 programming_language" in interpret

    bind = build_messages("next-semantic-v4", "bind", {}, {})[0]["content"]
    assert "need.object_type=null" in bind and "need.relation" in bind
    assert "列表收全符合该动作的各类对象" in bind
    assert "对象与所问动作无关的候选应排除" in bind


def test_default_prompts_distinguish_binding_notes_from_answer_limitations():
    bind = build_messages("next-semantic-v4", "bind", {}, {})[0]["content"]
    assert "显式返回 gaps=[]" in bind
    assert "选择理由、正常排除无关候选、问题未限定子类都不写入 gaps" in bind
    assert "身份歧义无法消解或关联缺少中间事实" in bind

    answer = build_messages("next-semantic-v4", "answer", {}, {})[0]["content"]
    assert "context.status=supported" in answer and "直接答出所问内容" in answer
    assert "省去“根据已记录的信息”“当前能确认的”“可能并不完整”等套话" in answer
    assert "partial 先答有依据的部分，再点明缺哪一项" in answer


def test_default_prompts_require_direct_list_evidence_and_full_fact_citations():
    bind = build_messages("next-semantic-v4", "bind", {}, {})[0]["content"]
    assert "只绑定明确符合问题限定条件及因果、目的指向的记录" in bind
    assert "把缺失之处写入 gaps" in bind
    answer = build_messages("next-semantic-v4", "answer", {}, {})[0]["content"]
    assert "version_citations 必须完整包含 context.facts 中每一条记录的 current_version_id" in answer


def test_default_prompts_distinguish_query_filters_and_witness_explanations():
    interpret = build_messages("next-semantic-v4", "interpret", {}, {})[0]["content"]
    assert "context 留 {}" in interpret
    assert "是非问句一律用 polarity=null" in interpret
    assert 'modality="fact"、polarity=null、as_stated=false' in interpret
    assert "modality=null、as_stated=true" in interpret
    answer = build_messages("next-semantic-v4", "answer", {}, {})[0]["content"]
    assert "是非问有充分正向事实" in answer
    assert "modality_mismatch 或 polarity_mismatch" in answer


def test_disabling_graph_preserves_direct_support_and_marks_mixed_answer_partial(tmp_path):
    trial = Trial(tmp_path, "mixed", graph=False)
    need = seed_path(trial)
    bind = trial.semantic.bind

    def mixed_binding(question, need, candidates):
        result = bind(question, need, candidates)
        return result.model_copy(update={"direct_version_ids": (result.paths[0].version_ids[0],)})

    trial.semantic.bind = mixed_binding
    answer = trial.ask("林与火山仪有什么关联？", need=need)
    assert answer.status == "partial" and "graph_disabled" in answer.evidence.gaps
    assert answer.source_citations == ("s1",) and not answer.evidence.paths
    assert not answer.evidence.coverage.enumeration_complete and answer.query_binding.paths


def test_negative_question_preserves_a_preceding_declaration(tmp_path):
    trial = Trial(tmp_path, "sentences")
    result = trial.write("s1", "我喜欢青梅。我是不是喜欢 Java？")
    assert [(p.content.object, p.content.polarity) for p in result.proposals] == [("青梅", "affirmed")]
    assert not trial.ask("我是不是喜欢 Java？").version_citations
