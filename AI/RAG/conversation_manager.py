"""In-memory, session-isolated conversation management for Phase 15."""

from __future__ import annotations

import re
import uuid
from typing import Any

from AI.RAG.context_builder import extract_assessment_context

_FOLLOWUP_PRONOUN_RE = re.compile(
    r"\b(?:those\s+skills?|these\s+skills?|those|them|they|that\s+role|this\s+role|"
    r"which\s+(?:skill\s+)?should\s+i\s+(?:learn|study)\s+first|which\s+one|that\s+skill|this\s+skill|"
    r"learn\s+it|study\s+it|study\s+first|for\s+it)\b",
    re.IGNORECASE,
)


class ConversationManager:
    """Lightweight in-memory session store (no external database or disk persistence)."""

    def __init__(self, *, max_history_turns: int = 6) -> None:
        if max_history_turns <= 0:
            raise ValueError("max_history_turns must be positive.")
        self.max_history_turns = max_history_turns
        self._sessions: dict[str, dict[str, Any]] = {}

    def create_session(
        self,
        *,
        session_id: str | None = None,
        assessment: dict[str, Any] | None = None,
    ) -> str:
        """Create or initialize an isolated conversation session."""
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        ctx = extract_assessment_context(assessment)
        self._sessions[sid] = {
            "session_id": sid,
            "assessment_context": ctx,
            "assessment_signature": self._assessment_signature(ctx),
            "history": [],
            "last_focus_skills": [],
            "last_turn_used_assessment": False,
        }
        return sid

    def get_session(self, session_id: str) -> dict[str, Any]:
        """Return session dictionary, creating an empty one if not present."""
        if session_id not in self._sessions:
            self.create_session(session_id=session_id)
        return self._sessions[session_id]

    @staticmethod
    def _assessment_signature(ctx: dict[str, Any] | None) -> tuple[Any, ...] | None:
        if not ctx:
            return None
        return (
            ctx.get("job_title"),
            ctx.get("domain"),
            tuple(ctx.get("required_skills") or []),
            tuple(ctx.get("matched_skills") or []),
            tuple(ctx.get("missing_required_skills") or []),
        )

    def set_assessment(
        self,
        session_id: str,
        assessment: dict[str, Any] | None,
        *,
        clear_history_on_change: bool = True,
    ) -> dict[str, Any] | None:
        """Attach or replace the session's assessment context, clearing stale history on change."""
        sess = self.get_session(session_id)
        new_ctx = extract_assessment_context(assessment)
        new_sig = self._assessment_signature(new_ctx)
        if clear_history_on_change and new_sig != sess["assessment_signature"]:
            sess["history"] = []
            sess["last_focus_skills"] = []
            sess["last_turn_used_assessment"] = False
        sess["assessment_context"] = new_ctx
        sess["assessment_signature"] = new_sig
        return new_ctx

    def reset_session(self, session_id: str, *, clear_assessment: bool = False) -> None:
        """Clear conversation history (and optionally assessment context) for a session."""
        sess = self.get_session(session_id)
        sess["history"] = []
        sess["last_focus_skills"] = []
        sess["last_turn_used_assessment"] = False
        if clear_assessment:
            sess["assessment_context"] = None
            sess["assessment_signature"] = None

    def add_turn(
        self,
        session_id: str,
        *,
        user_message: str,
        assistant_message: str,
        intent: str | None = None,
        focus_skills: list[str] | None = None,
        used_assessment_context: bool = False,
    ) -> None:
        """Append a user/assistant turn pair and enforce the bounded history window."""
        sess = self.get_session(session_id)
        sess["history"].append({"role": "user", "content": user_message, "intent": intent})
        sess["history"].append({"role": "assistant", "content": assistant_message, "intent": intent})
        max_msgs = self.max_history_turns * 2
        if len(sess["history"]) > max_msgs:
            sess["history"] = sess["history"][-max_msgs:]
        if focus_skills:
            sess["last_focus_skills"] = list(dict.fromkeys(focus_skills))[:8]
        sess["last_turn_used_assessment"] = bool(used_assessment_context)

    def resolve_followup(self, session_id: str, question: str) -> dict[str, Any]:
        """Resolve follow-up references using recent session turns and focus skills."""
        sess = self.get_session(session_id)
        q = " ".join((question or "").strip().split())
        prev_used_ass = bool(sess.get("last_turn_used_assessment", False))
        if not q:
            return {
                "resolved_question": q,
                "is_followup": False,
                "inherited_skills": [],
                "prev_turn_used_assessment": prev_used_ass,
            }

        is_followup = bool(sess["history"]) and bool(_FOLLOWUP_PRONOUN_RE.search(q))
        inherited = list(sess.get("last_focus_skills") or [])
        if is_followup and inherited:
            resolved = f"{q} (Context skills: {', '.join(inherited[:5])})"
        else:
            resolved = q
        return {
            "resolved_question": resolved,
            "is_followup": is_followup,
            "inherited_skills": inherited if is_followup else [],
            "prev_turn_used_assessment": prev_used_ass,
        }

    def format_history_for_prompt(self, session_id: str, *, max_chars: int = 900) -> str:
        """Return a compact, budget-bounded recent conversation snippet."""
        sess = self.get_session(session_id)
        history = sess.get("history") or []
        if not history:
            return ""
        lines: list[str] = []
        used = 0
        for msg in reversed(history[-4:]):
            prefix = "User" if msg["role"] == "user" else "Assistant"
            snippet = " ".join(str(msg.get("content") or "").split())[:220]
            line = f"{prefix}: {snippet}"
            if used + len(line) > max_chars:
                break
            lines.insert(0, line)
            used += len(line)
        return "\n".join(lines)
