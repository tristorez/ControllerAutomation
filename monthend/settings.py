"""Settings come from the environment (and a local ``.env`` file), never from code.

That keeps secrets out of the repository and lets a hosted version supply the same values
from its own configuration.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env() -> None:
    """Load ``.env`` from the current folder or the project folder, without overriding real environment values."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for candidate in (Path.cwd() / ".env", PROJECT_ROOT / ".env"):
        if candidate.exists():
            load_dotenv(candidate, override=False)
            break


@dataclass(frozen=True)
class Settings:
    workspace: Path              # the tool's memory, run folders and cached readings
    model: str                   # the AI model used to read scans, photos and contracts
    api_key_present: bool
    use_ai: bool                 # False runs with local reading only
    max_ai_parallel: int         # how many AI calls may run at once
    ai_timeout_seconds: float    # limit for one AI call
    ai_stage_seconds: float      # limit for the whole AI reading stage
    review_months: int           # accepted exceptions ask to be re-confirmed after this long


def get_settings(workspace: Path | str | None = None, use_ai: bool | None = None) -> Settings:
    load_env()
    key = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    chosen = Path(workspace or os.environ.get("MONTHEND_WORKSPACE") or (PROJECT_ROOT / "workspace"))
    ai_wanted = os.environ.get("MONTHEND_USE_AI", "1").strip().lower() not in {"0", "false", "no", "off"}
    return Settings(
        workspace=chosen if chosen.is_absolute() else (Path.cwd() / chosen),
        model=os.environ.get("MONTHEND_MODEL", "claude-opus-5-5").strip() or "claude-opus-5-5",
        api_key_present=key,
        use_ai=(key and ai_wanted) if use_ai is None else (use_ai and key),
        max_ai_parallel=int(os.environ.get("MONTHEND_AI_PARALLEL", "4")),
        ai_timeout_seconds=float(os.environ.get("MONTHEND_AI_TIMEOUT", "60")),
        ai_stage_seconds=float(os.environ.get("MONTHEND_AI_STAGE_LIMIT", "240")),
        review_months=int(os.environ.get("MONTHEND_REVIEW_MONTHS", "6")),
    )
