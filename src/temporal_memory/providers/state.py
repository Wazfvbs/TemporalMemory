"""Use the unchanged assertion-v3 model contract with the primary state API."""

from temporal_memory.extraction.layered import LayeredExtractor, LayeredMemoryPipeline
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.memory.retention import RetentionAnalyzer
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.retrieval.dense import DenseSemanticRetriever


def build_state_pipeline(store, config, chat, embedding=None):
    if config.memory_protocol != "assertion-v3":
        raise ValueError("state-v1 uses the existing assertion-v3 model contract")
    manager = StateMemoryManager(store, config.policy)
    generator = StructuredGenerator(chat, max_attempts=config.max_attempts, detailed_feedback=True)
    retriever = (DenseSemanticRetriever(embedding, top_k=config.top_k, query_instruction=config.query_instruction)
                 if embedding is not None else None)
    return LayeredMemoryPipeline(manager,
        LayeredExtractor(generator, config.predicates, subjects=config.subjects,
            entity_object_predicates=config.entity_object_predicates, object_kinds=config.object_kinds,
            open_relations=config.open_relations),
        RetentionAnalyzer(generator, manager.policy.config), retriever)
