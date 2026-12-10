"""
HTTP layer for the Compiler Lab.

POST /compile             -> runs the pipeline and returns the output of every phase
GET  /compile/languages   -> languages the UI can offer, with a sample program each

C and C++ run all 6 phases. Solidity currently runs Phases 1 and 2
(Stage 2 of the smart-contract work).
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .languages import LANGUAGES, get_language
from .lexer import lex
from .cparser import parse
from .solparser import parse_solidity      # Solidity Phase 2
from .semantic import generate_semantic     # Phase 3
from .tac_gen import generate_tac           # Phase 4
from .optimizer import optimize_tac         # Phase 5
from .codegen import generate_code          # Phase 6

router = APIRouter(prefix="/compile", tags=["compiler-lab"])

MAX_SOURCE_CHARS = 100_000


class CompileRequest(BaseModel):
    language: str = "c"
    source_code: str


@router.get("/languages")
def list_languages():
    return [
        {"id": l.id, "name": l.name, "notes": l.notes, "sample": l.sample, "samples": list(l.samples)}
        for l in LANGUAGES.values()
    ]


@router.post("")
def compile_source(payload: CompileRequest):
    try:
        lang = get_language(payload.language)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if len(payload.source_code) > MAX_SOURCE_CHARS:
        raise HTTPException(status_code=413, detail=f"Source too large (max {MAX_SOURCE_CHARS} characters).")
    if not payload.source_code.strip():
        raise HTTPException(status_code=400, detail="Please enter some source code first.")

    lexical = lex(lang, payload.source_code)

    # Solidity: Phases 1 and 2 only for now (Phases 3-6 come in later stages)
    if lang.id == "solidity":
        syntax = parse_solidity(lang, lexical["tokens"])
        return {
            "language": lang.id,
            "language_name": lang.name,
            "available_phases": ["lexical", "syntax"],
            "phases": {"lexical": lexical, "syntax": syntax},
        }

    syntax = parse(lang, lexical["tokens"])

    # Phase 3
    try:
        semantic = generate_semantic(syntax, payload.source_code)
    except Exception as e:
        semantic = {"steps": [], "issues": [{"line": 0, "col": None, "message": f"Semantic analysis failed: {e}"}]}

    # Phase 4
    intermediate = {"instructions": [], "errors": []}
    try:
        if isinstance(syntax, dict) and syntax.get("errors"):
            intermediate["errors"].append("Fix the syntax errors first.")
        else:
            intermediate["instructions"] = generate_tac(syntax)
    except Exception as e:
        intermediate["errors"].append(f"Intermediate code failed: {e}")

    # Phase 5
    optimize = {"steps": [], "errors": []}
    try:
        if intermediate["errors"] or not intermediate["instructions"]:
            optimize["errors"].append("Phase 5 needs the intermediate code from Phase 4 first.")
        else:
            optimize = optimize_tac(intermediate["instructions"], payload.source_code)
    except Exception as e:
        optimize["errors"].append(f"Optimization failed: {e}")

    # Phase 6 (uses the optimized code; falls back to Phase 4 code if Phase 5 failed)
    codegen = {"steps": [], "errors": []}
    try:
        final_code = optimize.get("final_code") if not optimize.get("errors") else None
        if not final_code:
            final_code = intermediate["instructions"]
        if intermediate["errors"] or not final_code:
            codegen["errors"].append("Phase 6 needs the code from the earlier phases first.")
        else:
            codegen = generate_code(final_code)
    except Exception as e:
        codegen["errors"].append(f"Code generation failed: {e}")

    return {
        "language": lang.id,
        "language_name": lang.name,
        "available_phases": ["lexical", "syntax", "semantic", "intermediate", "optimize", "codegen"],
        "phases": {
            "lexical": lexical,
            "syntax": syntax,
            "semantic": semantic,
            "intermediate": intermediate,
            "optimize": optimize,
            "codegen": codegen,
        },
    }