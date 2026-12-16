"""Interactive terminal career chatbot for Road2Hire (Phase 17)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from AI.RAG.rag_pipeline import RAGPipeline

COMMANDS_HELP = """
Available commands:
  /help        Show available commands
  /assessment  Show concise current assessment summary
  /roadmap     Generate a personalized structured learning roadmap
  /reset       Clear conversation history (keeps current assessment)
  /newjob      Enter a new job description and re-run assessment
  /exit        Exit the terminal chatbot
""".strip()


def _read_multiline_jd(prompt_text: str = "Paste Job Description (type 'END' on a new line when done):") -> str | None:
    print(prompt_text)
    lines: list[str] = []
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            return None
        if line.strip().upper() == "END":
            break
        lines.append(line)
    text = "\n".join(lines).strip()
    return text or None


def _print_assessment_summary(assessment: dict[str, Any] | None) -> None:
    if not assessment:
        print("No assessment loaded (General Career Assistant mode).")
        return
    jd = assessment.get("job_requirements") or {}
    sg = assessment.get("skill_gap") or {}
    rp = assessment.get("readiness_prediction") or {}
    miss_req = [m.get("requirement") for m in (sg.get("missing_required_skills") or []) if m.get("requirement")]
    miss_pref = [m.get("requirement") for m in (sg.get("missing_preferred_skills") or []) if m.get("requirement")]
    matched = [
        m.get("target_requirement") or m.get("requirement") or m.get("matched_skill") or m.get("candidate_skill")
        for m in (sg.get("matched_skills") or [])
        if (m.get("target_requirement") or m.get("requirement") or m.get("matched_skill") or m.get("candidate_skill"))
    ]
    for grp in sg.get("alternative_group_results") or []:
        if grp.get("satisfied") and isinstance(grp.get("best_match"), dict):
            bm = (
                grp["best_match"].get("target_requirement")
                or grp["best_match"].get("matched_skill")
                or grp["best_match"].get("requirement")
            )
            if bm and bm not in matched:
                matched.append(bm)
    ov = sg.get("overall_skill_compatibility")
    ov_str = f"{ov}" if ov is not None else "unavailable"
    print("=" * 68)
    print(f"Assessment Summary | Role: {jd.get('job_title') or 'Unspecified'} | Domain: {jd.get('domain')}")
    print(
        f"  Required Coverage : {sg.get('required_coverage')} | "
        f"Preferred Coverage: {sg.get('preferred_coverage')} | Overall: {ov_str}"
    )
    print(f"  Matched Skills    : {matched}")
    print(f"  Missing Required  : {miss_req}")
    if miss_pref:
        print(f"  Missing Preferred : {miss_pref}")
    if rp.get("enabled"):
        print(f"  Experimental Readiness: {rp.get('predicted_class')} (status={rp.get('status')}, abstain={rp.get('should_abstain')})")
    else:
        print("  Experimental Readiness: disabled by default")
    print("=" * 68)


def _print_rag_response(res: dict[str, Any]) -> None:
    print("-" * 68)
    print(f"[{res.get('status')}] (intent={res.get('intent')}, latency={res.get('timings', {}).get('total_ms')} ms)")
    print(res.get("answer") or "")

    sources = res.get("sources") or []
    if sources:
        print("\nSources:")
        for s in sources:
            cid = s.get("citation_id") or "-"
            print(f"  [{cid}] {s.get('title')} | {s.get('source_name')} | {s.get('source_ref')}")

    rm = res.get("structured_roadmap")
    if isinstance(rm, dict):
        print(f"\nStructured Roadmap ({rm.get('target_role')} | {rm.get('estimated_duration')} | {rm.get('study_time_assumptions')}):")
        for st in rm.get("ordered_stages") or []:
            print(f"  {st.get('title')} -> {st.get('skills_covered')}")
        for wk in rm.get("ordered_weeks") or []:
            print(f"  Week {wk.get('week_number')} ({wk.get('allocated_hours')}h): {wk.get('focus_skills')} — {wk.get('goal')}")
        cap = rm.get("capstone_project") or {}
        if cap:
            print(f"  Capstone: {cap.get('title')}")
        print(f"  Note: {rm.get('advisory_disclaimer')}")

    if res.get("warnings"):
        print("\nWarnings:")
        for w in res["warnings"]:
            print(f"  - {w}")
    if res.get("limitations"):
        print("\nLimitations:")
        for lim in res["limitations"][:3]:
            print(f"  - {lim}")
    print("-" * 68)


def run_cli(
    *,
    resume_path: str | None = None,
    jd_file: str | None = None,
    assessment_json: str | None = None,
    enable_experimental_readiness: bool = False,
    pipeline: RAGPipeline | None = None,
) -> int:
    """Run the interactive Road2Hire career assistant terminal loop."""
    if jd_file and assessment_json:
        print("Error: --jd-file cannot be combined with --assessment-json.")
        return 1
    if jd_file and not resume_path:
        print("Error: --jd-file requires --resume.")
        return 1

    rag = pipeline if pipeline is not None else RAGPipeline()
    assessment: dict[str, Any] | None = None
    active_resume_path: Path | None = None

    if assessment_json:
        j_path = Path(assessment_json.strip().strip('"').strip("'"))
        if not j_path.is_file():
            print(f"Assessment JSON not found: {j_path}")
            return 1
        assessment = json.loads(j_path.read_text(encoding="utf-8"))
    elif resume_path:
        active_resume_path = Path(resume_path.strip().strip('"').strip("'"))
        if not active_resume_path.is_file():
            print(f"Resume PDF not found: {active_resume_path}")
            return 1
        if jd_file:
            jf_path = Path(jd_file.strip().strip('"').strip("'"))
            if not jf_path.exists():
                print(f"Error: JD file not found: {jf_path}")
                return 1
            if not jf_path.is_file():
                print(f"Error: JD path is not a file: {jf_path}")
                return 1
            try:
                jd_text = jf_path.read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeDecodeError) as exc:
                print(f"Error: Unable to read JD file '{jf_path}': {exc}")
                return 1
            if not jd_text:
                print(f"Error: JD file is empty: {jf_path}")
                return 1
            print(f"Loaded JD file: {jf_path} ({len(jd_text.splitlines())} lines, {len(jd_text)} chars)")
        else:
            jd_text = _read_multiline_jd()
        if not jd_text:
            print("Empty job description; starting in General Career Assistant mode.")
        else:
            from AI.Pipeline import analyze_resume_for_job

            assessment = analyze_resume_for_job(
                active_resume_path,
                jd_text,
                enable_experimental_readiness=enable_experimental_readiness,
            )

    sid = rag.start_session(assessment=assessment)
    print("\nRoad2Hire Career Assistant (local, privacy-preserving, non-persistent session)")
    _print_assessment_summary(assessment)
    print("Type your question, or /help for commands. Type /exit to quit.\n")

    while True:
        try:
            user_input = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting Road2Hire Career Assistant.")
            break

        if not user_input:
            continue
        cmd = user_input.casefold()
        if cmd in ("/exit", "exit", "quit"):
            rag.close_session(sid)
            print("Session closed. Goodbye.")
            break
        if cmd == "/help":
            print(COMMANDS_HELP)
            continue
        if cmd == "/assessment":
            _print_assessment_summary(assessment)
            continue
        if cmd == "/reset":
            rag.reset_session(sid, clear_assessment=False)
            print("Conversation history cleared (assessment preserved).")
            continue
        if cmd == "/newjob":
            if active_resume_path is None:
                raw_r = input("Enter local Resume PDF path (or press Enter to cancel): ").strip().strip('"').strip("'")
                if not raw_r:
                    continue
                cand_path = Path(raw_r)
                if not cand_path.is_file():
                    print(f"Resume PDF not found: {cand_path}")
                    continue
                active_resume_path = cand_path
            jd_text = _read_multiline_jd()
            if not jd_text:
                print("Cancelled /newjob (empty job description).")
                continue
            from AI.Pipeline import analyze_resume_for_job

            assessment = analyze_resume_for_job(
                active_resume_path,
                jd_text,
                enable_experimental_readiness=enable_experimental_readiness,
            )
            rag.set_assessment(sid, assessment)
            _print_assessment_summary(assessment)
            continue
        if cmd == "/roadmap":
            res = rag.ask("Create a personalized 4-week learning roadmap for my target job.", session_id=sid)
            _print_rag_response(res)
            continue

        res = rag.ask(user_input, session_id=sid)
        _print_rag_response(res)

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Road2Hire Interactive Career Assistant CLI")
    parser.add_argument("--resume", type=str, default=None, help="Optional path to resume PDF for Mode 2")
    parser.add_argument("--jd-file", type=str, default=None, help="Optional path to UTF-8 job description text file")
    parser.add_argument("--assessment-json", type=str, default=None, help="Optional precomputed assessment JSON")
    parser.add_argument(
        "--enable-experimental-readiness",
        action="store_true",
        help="Opt in to experimental readiness prediction (disabled by default)",
    )
    args = parser.parse_args()
    raise SystemExit(
        run_cli(
            resume_path=args.resume,
            jd_file=args.jd_file,
            assessment_json=args.assessment_json,
            enable_experimental_readiness=args.enable_experimental_readiness,
        )
    )


if __name__ == "__main__":
    main()
