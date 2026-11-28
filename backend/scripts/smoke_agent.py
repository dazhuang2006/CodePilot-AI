import sys

from langchain_core.messages import AIMessage, ToolMessage

from backend.app.agent.agent import get_agent
from backend.app.core.settings import get_settings

DEFAULT_QUESTION = "现在几点了？先调用工具确认，再用一句话告诉我。"


def main() -> int:
    question = " ".join(sys.argv[1:]).strip() or DEFAULT_QUESTION
    settings = get_settings()



    agent = get_agent()
    result = agent.invoke({"messages": [{"role": "user", "content": question}]})

    # 逐条打印消息，看清 Agent 的完整轨迹
    for i, message in enumerate(result["messages"], start=1):
        kind = type(message).__name__
        print(f"\n[{i}] {kind}")
        if isinstance(message, AIMessage):
            if message.tool_calls:
                for call in message.tool_calls:
                    print(f"     -> 调用工具 {call['name']}({call['args']})  id={call['id']}")
            if message.content:
                print(f"     content: {message.content}")
        elif isinstance(message, ToolMessage):
            print(f"     {message.name} 返回: {message.content}")
        else:
            print(f"     {message.content}")
        print(f"model = {settings.llm_model} | base = {settings.llm_base_url}")

    final = result["messages"][-1]
    print("\n" + "=" * 70)
    print("最终回答:", final.content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())