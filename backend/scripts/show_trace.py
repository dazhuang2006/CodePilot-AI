"""查看执行轨迹：python -m backend.scripts.show_trace [--list | run_id]"""

import sys

from backend.app.agent.middleware import trace


def main() -> int:
    args = sys.argv[1:]

    if not args or args[0] == "--list":
        rows = trace.list_runs()
        if not rows:
            print("还没有轨迹记录")
            return 0
        print(f"{'run_id':<14} {'状态':<7} {'耗时':>8} {'模型':>4} {'工具':>4} {'tokens':>7}  任务")
        for r in rows:
            print(f"{r['run_id']:<14} {r['status']:<7} {r['duration_ms']:>7}ms "
                  f"{r['model_calls']:>4} {r['tool_calls']:>4} {r['tokens']:>7}  {r['task']}")
        return 0

    events = trace.read_run(args[0])
    if not events:
        print(f"没有找到轨迹: {args[0]}")
        return 1
    print(trace.format_timeline(events))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())