import sys

from langchain_core.messages import AIMessage, ToolMessage

from backend.app.agent.runner import run_agent
from backend.app.core.settings import get_settings

DEFAULT_QUESTION = "现在几点了？先调用工具确认，再用一句话告诉我。"


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--workspace=")]
    workspace = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--workspace=")), None)
    question = " ".join(sys.argv[1:]).strip() or DEFAULT_QUESTION
    settings = get_settings()

    print(f"model = {settings.llm_model} | base = {settings.llm_base_url}")
    print(f"user  = {question}")

    result = run_agent(question)

    for index, message in enumerate(result.messages, start=1):
        print(f"\n[{index}] {type(message).__name__}")
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                print(f"     -> {call['name']}({call['args']})")
            if message.content:
                print(f"     {message.content}")
        elif isinstance(message, ToolMessage):
            print(f"     {message.name} 返回: {message.content}")
        else:
            print(f"     {message.content}")

    print("\n" + "=" * 70)
    print(f"回答: {result.answer}")
    print(
        f"统计: 模型 {result.model_calls} 次 | 工具 {result.tool_calls} 次 | "
        f"tokens in={result.input_tokens} out={result.output_tokens} total={result.total_tokens} | "
        f"{result.duration_ms} ms"
    )
    result = run_agent(question, workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())