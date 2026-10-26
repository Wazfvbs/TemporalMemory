"""Online-only instrumentation; committed events and paid calls stay distinguishable."""
from contextlib import contextmanager
from datetime import timedelta
from time import perf_counter

from temporal_memory.api.contracts import now
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.providers.base import ModelCallError
from temporal_memory.storage.state import StateStore


def wire(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [wire(v) for v in value]
    return value


class EventStore(StateStore):
    """Publish processing milestones only AFTER the domain transaction commits."""
    def __init__(self, path, emit):
        self.emit = emit
        self.pending_events = []
        super().__init__(path)

    @contextmanager
    def transaction(self):
        self.pending_events = []
        try:
            with super().transaction():
                yield
        except BaseException:
            self.pending_events = []
            raise
        events, self.pending_events = self.pending_events, []
        for record in events:
            phase = {"received": "source_checkpoint", "extracted": "assertions", "prepared": "preparation",
                     "applied": "storage", "failed": "pipeline"}[record.phase]
            data = {"processing_event": wire(record)}
            if record.phase == "extracted":
                data["assertions"] = wire([r for r in self.assertions(record.user_id)
                                           if r.episode_id == record.episode_id])
            self.emit(phase, "failed" if record.phase == "failed" else "completed", data)

    def add_processing_event(self, record):
        super().add_processing_event(record)
        self.pending_events.append(record)


class MeteredBackend:
    def __init__(self, backend, emit, meter, kind, limit):
        self.backend, self.emit, self.meter, self.kind, self.limit = backend, emit, meter, kind, limit
        self.info = backend.info
        self.last_usage = None
        if hasattr(backend, "settings"):
            self.settings = backend.settings
        # Existing HTTP embedding adapter returns vectors only. Observe its
        # envelope on this new instance; preserve the original validation path.
        if kind == "embedding" and hasattr(backend, "_client"):
            original_post = backend._client.post

            def post_with_usage(*args):
                response = original_post(*args)
                usage = response.get("usage")
                self.last_usage = usage if isinstance(usage, dict) else None
                return response

            backend._client.post = post_with_usage

    def _call(self, operation, *args):
        if sum(self.meter[k + "_calls"] for k in ("chat", "embedding")) >= self.limit:
            raise ModelCallError("run_call_limit_exceeded")
        self.meter[self.kind + "_calls"] += 1
        if not self.info.is_mock:
            self.meter["real_api_calls"] += 1
        self.last_usage = None
        self.emit(self.kind, "running", {"model": wire(self.info), "call": self.meter[self.kind + "_calls"]})
        started = perf_counter()
        status, response = "completed", None
        try:
            response = operation(*args)
            return response
        except Exception as exc:
            status = "failed"
            response = exc
            raise
        finally:
            usage = {"prompt_tokens": getattr(response, "prompt_tokens", None),
                     "completion_tokens": getattr(response, "completion_tokens", None)}
            if self.last_usage is not None:
                usage["prompt_tokens"] = self.last_usage.get("prompt_tokens")
                usage["total_tokens"] = self.last_usage.get("total_tokens")
            usage = {key: value if type(value) is int and value >= 0 else None for key, value in usage.items()}
            self.meter["calls"].append({"kind": self.kind, "status": status,
                "elapsed_ms": (perf_counter() - started) * 1000, **usage,
                "error_code": getattr(response, "code", None),
                "transport_category": getattr(response, "category", None)})
            self.emit(self.kind, status, self.meter["calls"][-1])

    def generate(self, messages, schema):
        return self._call(self.backend.generate, messages, schema)

    def embed(self, texts):
        return self._call(self.backend.embed, texts)


class OnlineGenerator(StructuredGenerator):
    """Expose legacy write targets alongside prior shared state; never relabel outputs."""
    def __init__(self, backend, manager, episode, processed_at, emit, **kwargs):
        super().__init__(backend, **kwargs)
        self.manager, self.episode, self.processed_at, self.emit = manager, episode, processed_at, emit

    def run(self, **kwargs):
        task = kwargs["task"]
        if task == "extraction":
            kwargs["prompt_version"] += "+online-coverage-v1"
            kwargs["instruction"] += (
                "\n在线抽取覆盖检查：逐句检查独立断言，不能用一个宽泛关系代替其他明确关系。"
                "普通喜欢对象使用 likes，喜欢吃或食用使用 eats；只有原文明确说编程语言、代码语言或开发语言时使用 likes_language。"
                "苹果、水果、品牌和英文词本身都不能作为编程语言证据；对象类型必须独立判断，未知就保留未知。"
                "同一句涉及参与对象、所用工具、个人偏好时，分别抽取原文明确支持的关系；"
                "工具用于某项目时按原文把项目与工具关联，不能仅记录参与项目，也不能凭共现新增关系。"
                "每条断言必须有原文引用。年份、日期和数量通常是属性值，不自动成为独立主体。"
                "纠错时保留被纠正事实的语义主体与时间角色；过去事件的年份更正仍是历史事实，"
                "不因更正消息发生在现在就改为当前事实。不能猜测未出现的历史身份。"
                "分别判断模态、肯否、条件和时间：没有日期不等于内容含糊；"
                "用户的肯定陈述没有外部验证不等于极性未知；没有条件表达不等于条件未知。"
                "只对原文实际含糊的维度标记不确定；传闻、计划、假设和明确条件仍须如实保留。"
            )
        if task == "relations":
            payload = dict(kwargs["payload"])
            candidate = payload["candidate"]
            prior = None
            if candidate["predicate"] in self.manager.policy.config.single_valued_predicates:
                prior = self.manager.preview_state(TemporalRequest(
                    user_id=self.episode.user_id, subject=candidate["subject"], predicate=candidate["predicate"],
                    mode="latest_known", known_as_of=self.processed_at - timedelta(microseconds=1),
                    evaluated_at=now(), reference_at=self.processed_at, interpretation="reanalysis",
                    condition=candidate["condition"]))
            payload["prior_shared_state"] = wire(prior)
            kwargs["payload"] = payload
            kwargs["prompt_version"] += "+online-context-v1"
            kwargs["instruction"] += (
                "\nmemories 是旧存储投影中的写入候选，并不保证代表当前状态。"
                "prior_shared_state 是本消息进入前的独立状态裁定，不是新事实或可写入目标。"
                "不要据此伪造取代意图；关系与兼容性仍逐项比较 memories，目标 ID 只能来自 memories。")
            self.emit("retrieval", "completed", {"candidates": payload["memories"],
                       "candidate": candidate, "prior_shared_state": wire(prior),
                       "candidate_view": "legacy_storage_targets"})
        self.emit(task, "running", {"prompt_version": kwargs["prompt_version"], "input": kwargs["payload"]})
        result = super().run(**kwargs)
        self.emit(task, "completed", {"output": wire(result.value), "attempts": wire(result.attempts)})
        return result
