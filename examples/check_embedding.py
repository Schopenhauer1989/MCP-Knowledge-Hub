from pathlib import Path

from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext


def main() -> None:
    profile = Path(__file__).resolve().parent / "config/local.yaml"
    context = ExecutionContext(trace_id="offline")
    texts = ["重试三次", "检查网络"]
    with Registry(resolve_config(profile, environ={})) as registry:
        encoder = registry.embedding()
        documents = encoder.embed_documents(texts, context)
        if isinstance(documents, ContractError):
            raise SystemExit(documents.model_dump_json())
        if len(documents) != len(texts):
            raise SystemExit("Unexpected document count")
        query = encoder.embed_query(
            "超时后怎么办", context, expected_space=documents[0].space
        )
        if isinstance(query, ContractError):
            raise SystemExit(query.model_dump_json())
        if any(document.space != query.space for document in documents):
            raise SystemExit("Incompatible document and query spaces")
        print(len(documents), len(query.values), query.space.id)


if __name__ == "__main__":
    main()
