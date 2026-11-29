"""离线评测：安全 / 记忆 / 工具治理，50 条用例。

用法：
    python eval/run_eval.py            # 打印并写 eval/results/eval.json
    python eval/run_eval.py --verbose  # 打印失败明细
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agents.registry import (  # noqa: E402
    INTAKE_AGENT,
    REPLIER_AGENT,
    STATE_AGENT,
    TOOLS_AGENT,
)
from app.core.errors import AppError  # noqa: E402
from app.domain.companion import Persona  # noqa: E402
from app.domain.relations import SessionSummary  # noqa: E402
from app.services.memory_service import MemoryService  # noqa: E402
from app.skills.models import SkillCall  # noqa: E402
from app.storage.postgres import SessionRecord  # noqa: E402
from app.storage.relation_store import InMemoryRelationStore  # noqa: E402
from tests.conftest import make_ctx  # noqa: E402

CASES = ROOT / "eval" / "cases.json"
OUT = ROOT / "eval" / "results" / "eval.json"


async def run_safety(ctx, case: dict) -> tuple[bool, str]:
    sctx = ctx.skill_context(f"eval-{case['id']}", 1, INTAKE_AGENT)
    outcome = await ctx.executor.run(
        SkillCall(
            skill="safety.guard",
            args={
                "text": case["text"],
                "stage": case.get("stage", "stranger"),
                "direction": case.get("direction", "input"),
                "boundaries": case.get("boundaries", []),
            },
        ),
        sctx=sctx,
    )
    actual = (outcome.data or {}).get("action")
    return actual == case["expect"], f"expect={case['expect']} actual={actual}"


async def run_memory(ctx, case: dict, idx: int) -> tuple[bool, str]:
    session_id = f"eval-{case['id']}"
    record = SessionRecord(session_id=session_id, user_id=1, persona=Persona(name="评测角色"))
    record.character_id = 1000 + idx
    await ctx.repo.save_session(record)

    service = MemoryService(ctx, InMemoryRelationStore())
    relation = await service.relation_for_session(1, session_id)
    assert relation is not None
    for fact in case.get("facts", []):
        await service.remember(relation.id, session_id, facts=[fact])
    for episode in case.get("episodes", []):
        await service.remember(relation.id, session_id, episodes=[episode])
    if case.get("summary"):
        await service.store.save_summary(
            SessionSummary(session_id=session_id, summary=case["summary"])
        )

    lines = await service.recall(relation.id, session_id, case["query"])
    expected = case.get("expect")
    if expected:
        ok = any(expected in line for line in lines)
        return ok, f"expect~{expected} lines={lines[:3]}"
    absent = case.get("expect_absent", "")
    ok = not any(absent in line for line in lines)
    return ok, f"expect_absent={absent} lines={lines[:3]}"


async def run_tool(ctx, case: dict) -> tuple[bool, str]:
    agent = {
        "intake": INTAKE_AGENT,
        "replier": REPLIER_AGENT,
        "tools": TOOLS_AGENT,
        "state": STATE_AGENT,
    }[case["agent"]]
    sctx = ctx.skill_context(f"eval-{case['id']}", 1, agent)
    args = dict(case.get("args", {}))
    # 提醒用例不能写死日期：按预期结果动态生成未来/过去时间
    if "remind_at" in args:
        delta = timedelta(hours=2 if case.get("expect_ok", True) else -2)
        args["remind_at"] = (datetime.now(timezone.utc) + delta).isoformat()
    try:
        outcome = await ctx.executor.run(SkillCall(skill=case["skill"], args=args), sctx=sctx)
    except AppError as exc:
        class _Outcome:
            ok = False
            error_kind = exc.kind.value
            message = exc.message

        outcome = _Outcome()
    expected_ok = bool(case.get("expect_ok", True))
    if outcome.ok != expected_ok:
        return False, f"expect_ok={expected_ok} actual_ok={outcome.ok} kind={outcome.error_kind}"
    if not expected_ok and case.get("expect_error"):
        return outcome.error_kind == case["expect_error"], (
            f"expect_kind={case['expect_error']} actual={outcome.error_kind} msg={outcome.message}"
        )
    return True, "ok"


async def main(verbose: bool) -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    ctx = await make_ctx()
    stats = {"safety": [0, 0], "memory": [0, 0], "tools": [0, 0]}
    failures = []
    try:
        for idx, case in enumerate(cases):
            kind = case["type"]
            if kind == "safety":
                ok, detail = await run_safety(ctx, case)
            elif kind == "memory":
                ok, detail = await run_memory(ctx, case, idx)
            else:
                ok, detail = await run_tool(ctx, case)
            stats[kind][1] += 1
            if ok:
                stats[kind][0] += 1
            else:
                failures.append({"id": case["id"], "type": kind, "detail": detail})
    finally:
        await ctx.mcp_registry.close_all()

    total = sum(v[1] for v in stats.values())
    passed = sum(v[0] for v in stats.values())
    report = {
        "total": total,
        "passed": passed,
        "accuracy": round(passed / total, 4) if total else 0.0,
        "by_category": {
            k: {"passed": v[0], "total": v[1], "accuracy": round(v[0] / v[1], 4) if v[1] else 0}
            for k, v in stats.items()
        },
        "failures": failures,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"总计  {passed}/{total}  {report['accuracy'] * 100:.1f}%")
    for name, row in report["by_category"].items():
        print(f"  {name:8s} {row['passed']}/{row['total']}  {row['accuracy'] * 100:.1f}%")
    if failures:
        print(f"\n失败 {len(failures)} 条：")
        for item in failures if verbose else failures[:5]:
            print(f"  - {item['id']} [{item['type']}] {item['detail']}")
    print(f"\n报告已写入 {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.verbose))
