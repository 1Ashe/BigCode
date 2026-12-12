from __future__ import annotations

import asyncio
from typing import Any

from .console import BigCodeTUI
from .prompt import prompt_output, read_input, read_line_plain, read_yes_no_plain


async def approve_tool(line: str) -> bool:
    return await asyncio.to_thread(read_yes_no_plain, f"{line} [y/N] ")


async def approve_plan(plan: str, plan_file: str) -> dict:
    return await asyncio.to_thread(read_plan_approval, plan, plan_file)


async def ask_questions(questions: list[dict[str, Any]]) -> list[dict]:
    return await asyncio.to_thread(read_questions, questions)


def read_plan_approval(plan: str, plan_file: str, *, ui: BigCodeTUI | None = None) -> dict:
    render_plan = getattr(ui, "plan_approval", None)
    if callable(render_plan):
        render_plan(plan_file, plan)
    else:
        lines = ("\n--- Plan Approval Request ---", f"Plan file: {plan_file}", plan, "--- End Plan ---")
        for line in lines:
            if ui is not None:
                ui.print(line)
            else:
                print(line, file=prompt_output.get())
    prompt = "Approve this plan? [y/N] "
    try:
        approved = read_yes_no_plain(prompt) if ui is not None else read_input(prompt).strip().lower() in {"y", "yes"}
        feedback = "" if approved else read_line_plain("Feedback for the plan (optional): ")
    except (EOFError, KeyboardInterrupt):
        return {"approved": False, "feedback": ""}
    return {"approved": approved, "feedback": feedback}


def read_questions(questions: list[dict[str, Any]]) -> list[dict]:
    answers = []
    output = prompt_output.get()
    for number, question in enumerate(questions, start=1):
        text = question["question"]
        kind = question.get("kind", "single")
        options = question["options"]
        print(f"\nQuestion {number}: {text}", file=output)
        for idx, option in enumerate(options, start=1):
            suffix = " [recommended]" if idx == 1 else ""
            description = f" - {option['description']}" if option.get("description") else ""
            print(f"  {idx}. {option['label']}{suffix}{description}", file=output)
        print(f"  {len(options) + 1}. Other", file=output)
        raw = read_input("Answer: ").strip()
        labels = [option["label"] for option in options]
        if kind == "multiple":
            selected = [_parse_answer(part.strip(), labels, multiple=True) for part in raw.split(",")]
            values = [value for value in selected if value] or [labels[0]]
            answers.append({"question": text, "kind": kind, "answers": values})
        else:
            answer = _parse_answer(raw, labels) if raw else labels[0]
            answers.append({"question": text, "kind": kind, "answer": answer})
    return answers


def _parse_answer(raw: str, labels: list[str], *, multiple: bool = False) -> str:
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(labels):
            return labels[idx - 1]
        if idx == len(labels) + 1:
            return read_input("Other: ").strip()
        if multiple:
            return ""
    return raw
