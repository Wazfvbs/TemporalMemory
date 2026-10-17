"""Optional local adapters. Existing directories only; never download weights."""

from __future__ import annotations

from pathlib import Path

from temporal_memory.contracts.inference import GenerationSettings, ModelInfo
from temporal_memory.providers.base import ChatReply, ModelCallError, validated_vectors


def existing_model_directory(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError("an existing local model directory is required; downloads are disabled")
    return resolved


class LocalBGEBackend:
    def __init__(self, path, *, model_id="BAAI/bge-small-zh-v1.5", revision=None, device="cpu"):
        self.path = existing_model_directory(path)
        self.device = device
        self.info = ModelInfo(provider="local-bge", model_id=model_id, revision=revision)
        self._encoder = None

    def embed(self, texts):
        if not texts:
            return ()
        if self._encoder is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise ModelCallError("missing_local_embedding_dependencies") from None
            self._encoder = SentenceTransformer(
                str(self.path), device=self.device, local_files_only=True, trust_remote_code=False,
            )
        try:
            values = self._encoder.encode(
                list(texts), normalize_embeddings=True, show_progress_bar=False, convert_to_numpy=True,
            ).tolist()
        except (RuntimeError, OSError, ValueError):
            raise ModelCallError("local_embedding_failed") from None
        return validated_vectors(values, len(texts))


class LocalQwenBackend:
    def __init__(
        self, path, *, model_id="Qwen/Qwen3-4B-Instruct-2507", revision=None,
        device="cpu", settings: GenerationSettings | None = None,
    ):
        self.path = existing_model_directory(path)
        self.device = device
        self.settings = settings or GenerationSettings(response_mode="prompt_only")
        if self.settings.response_mode != "prompt_only":
            raise ValueError("local generation uses prompt_only followed by strict validation")
        self.info = ModelInfo(provider="local-qwen", model_id=model_id, revision=revision)
        self._tokenizer = self._model = None

    def generate(self, messages, schema):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError:
            raise ModelCallError("missing_local_llm_dependencies") from None
        try:
            if self._model is None:
                self._tokenizer = AutoTokenizer.from_pretrained(
                    str(self.path), local_files_only=True, trust_remote_code=False,
                )
                self._model = AutoModelForCausalLM.from_pretrained(
                    str(self.path), local_files_only=True, trust_remote_code=False, torch_dtype="auto",
                ).to(self.device).eval()
            tokenizer, model = self._tokenizer, self._model
            template_options = {}
            if self.settings.enable_thinking is not None:
                template_options["enable_thinking"] = self.settings.enable_thinking
            text = tokenizer.apply_chat_template(list(messages), tokenize=False, add_generation_prompt=True, **template_options)
            inputs = tokenizer([text], return_tensors="pt").to(model.device)
            options = {"max_new_tokens": self.settings.max_tokens, "do_sample": self.settings.temperature > 0}
            if self.settings.temperature > 0:
                options["temperature"] = self.settings.temperature
            # Avoid changing global random state for deterministic greedy decoding.
            if options["do_sample"] and self.settings.seed is not None:
                raise ModelCallError("local_sampling_seed_not_supported")
            with torch.inference_mode():
                generated = model.generate(**inputs, **options)
            length = inputs["input_ids"].shape[-1]
            output = generated[0][length:].tolist()
            eos = model.generation_config.eos_token_id
            eos_ids = set(eos if isinstance(eos, list) else [eos])
            if len(output) >= self.settings.max_tokens and output[-1] not in eos_ids:
                raise ModelCallError("incomplete_completion", retryable=True)
            return ChatReply(tokenizer.decode(output, skip_special_tokens=True), length, len(output))
        except ModelCallError:
            raise
        except (RuntimeError, OSError, ValueError):
            raise ModelCallError("local_generation_failed") from None
