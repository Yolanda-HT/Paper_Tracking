from __future__ import annotations

import base64
import json
import re
from typing import Any
import httpx

from app.config import SKILL_REF_DIR, get_settings
from app.services.filename_utils import abbreviate_journal, build_local_pdf_filename


GEMINI_API_BASE = "https://generativelanguage.googleapis.com"


def _load_skill_prompt_sections() -> tuple[str, str]:
    """Load the canonical system instruction & user prompt from the workspace paper-synthesis skill."""
    prompt_file = SKILL_REF_DIR / "gemini_prompt.md"
    if prompt_file.exists():
        raw = prompt_file.read_text(encoding="utf-8")
        blocks = re.findall(r"```text\s*(.*?)```", raw, flags=re.DOTALL)
        if len(blocks) >= 2:
            return blocks[0].strip(), blocks[1].strip()
    # Safe fallback if skill directory is relocated
    return (
        "You are a senior research scientist across Immunology, Vaccinology, NGS, ML, Protein Language Models, "
        "AI, and Computational Biology. Analyze the PDF and return valid JSON strictly matching the schema. "
        "Structure executive_summary.tldr as nested Markdown bullet points (Background (Challenge), New Invention "
        "with nested Method and Result sub-bullets, and Significance) blending self-contained prose with direct "
        "verbatim citations (page/section/figure references). Begin every item in executive_summary.key_contributions "
        "with a one-sentence high-level summary of what it addresses, followed by technical details. In methodology, "
        "explicitly associate each model system, cohort, assay/readout, pipeline step, dataset, and baseline with its "
        "corresponding Figure(s)/Table(s)/Panel(s). Include every main figure and table with its 1-based page_number, "
        "goal_and_takeaway, experiment_design, results, and panels.",
        "Analyze the attached scientific paper PDF and return the complete structured synthesis JSON.",
    )


def _load_clean_gemini_schema() -> dict[str, Any]:
    """Load schema.json and adapt JSON Schema Draft 2020-12 union types for Gemini responseSchema."""
    schema_file = SKILL_REF_DIR / "schema.json"
    raw = json.loads(schema_file.read_text(encoding="utf-8"))
    return _convert_for_gemini(raw)


def _convert_for_gemini(node: Any) -> Any:
    if isinstance(node, list):
        return [_convert_for_gemini(x) for x in node]
    if not isinstance(node, dict):
        return node

    out: dict[str, Any] = {}
    for k, v in node.items():
        if k in ("$schema", "title", "minItems"):
            continue
        if k == "type" and isinstance(v, list):
            non_null = [t for t in v if t != "null"]
            out["type"] = non_null[0] if non_null else "string"
            if "null" in v:
                out["nullable"] = True
        else:
            out[k] = _convert_for_gemini(v)
    return out


async def _upload_ephemeral_file(
    client: httpx.AsyncClient, api_key: str, pdf_bytes: bytes, display_name: str
) -> tuple[str, str]:
    """Upload PDF via Gemini Files API resumable upload; returns (file_name, file_uri)."""
    start_resp = await client.post(
        f"{GEMINI_API_BASE}/upload/v1beta/files",
        params={"key": api_key},
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(pdf_bytes)),
            "X-Goog-Upload-Header-Content-Type": "application/pdf",
            "Content-Type": "application/json",
        },
        json={"file": {"display_name": display_name}},
    )
    start_resp.raise_for_status()
    upload_url = start_resp.headers["x-goog-upload-url"]

    up_resp = await client.post(
        upload_url,
        headers={
            "Content-Length": str(len(pdf_bytes)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        content=pdf_bytes,
    )
    up_resp.raise_for_status()
    file_obj = up_resp.json().get("file") or {}
    return file_obj["name"], file_obj["uri"]


async def _delete_ephemeral_file(client: httpx.AsyncClient, api_key: str, file_name: str) -> None:
    try:
        await client.delete(f"{GEMINI_API_BASE}/v1beta/{file_name}", params={"key": api_key})
    except Exception:
        pass


async def synthesize_pdf_with_gemini(
    pdf_bytes: bytes,
    *,
    filename_hint: str = "paper.pdf",
    known_metadata_hint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send PDF bytes ephemerally to Gemini API and return structured JSON matching paper-synthesis schema.

    Uses inline data for PDFs <= 14 MB (zero temporary cloud persistence) or Gemini Files API with
    guaranteed deletion in `finally` for larger PDFs.
    """
    settings = get_settings()
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in your .env or hosting environment variables."
        )

    system_instruction, user_prompt = _load_skill_prompt_sections()
    if known_metadata_hint:
        user_prompt += (
            "\n\nPre-resolved external metadata (verify against the PDF and enrich missing affiliations/details):\n"
            + json.dumps(known_metadata_hint, ensure_ascii=False)
        )

    gemini_schema = _load_clean_gemini_schema()
    model = settings.gemini_model.strip() or "gemini-2.5-flash"

    uploaded_file_name: str | None = None
    async with httpx.AsyncClient(timeout=240.0) as client:
        try:
            if len(pdf_bytes) <= 14 * 1024 * 1024:
                pdf_part: dict[str, Any] = {
                    "inline_data": {
                        "mime_type": "application/pdf",
                        "data": base64.b64encode(pdf_bytes).decode("ascii"),
                    }
                }
            else:
                uploaded_file_name, file_uri = await _upload_ephemeral_file(
                    client, api_key, pdf_bytes, filename_hint
                )
                pdf_part = {
                    "file_data": {
                        "mime_type": "application/pdf",
                        "file_uri": file_uri,
                    }
                }

            payload = {
                "system_instruction": {"parts": [{"text": system_instruction}]},
                "contents": [
                    {
                        "role": "user",
                        "parts": [pdf_part, {"text": user_prompt}],
                    }
                ],
                "generationConfig": {
                    "temperature": 0.15,
                    "responseMimeType": "application/json",
                    "responseSchema": gemini_schema,
                },
            }

            resp = await client.post(
                f"{GEMINI_API_BASE}/v1beta/models/{model}:generateContent",
                params={"key": api_key},
                json=payload,
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:600]}")

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini API returned no candidates: {json.dumps(data)[:500]}")

            parts = (candidates[0].get("content") or {}).get("parts") or []
            raw_text = "".join(p.get("text", "") for p in parts).strip()
            if not raw_text:
                raise RuntimeError("Gemini API returned an empty response.")

            # Clean accidental code fences if any
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()

            parsed = json.loads(raw_text)
            return normalize_synthesis_output(parsed)
        finally:
            if uploaded_file_name:
                await _delete_ephemeral_file(client, api_key, uploaded_file_name)


def normalize_synthesis_output(synthesis: dict[str, Any]) -> dict[str, Any]:
    """Ensure required keys, standardized local filename, and clean types exist."""
    meta = synthesis.setdefault("metadata", {})
    authors = meta.get("authors") or []
    journal = meta.get("journal")
    j_abbr = meta.get("journal_abbreviation") or abbreviate_journal(journal)
    meta["journal_abbreviation"] = j_abbr
    meta["suggested_local_filename"] = build_local_pdf_filename(
        year=meta.get("year"),
        journal=journal,
        authors=authors,
        title=meta.get("title"),
        journal_abbreviation=j_abbr,
    )
    meta.setdefault("domain_tags", [])
    meta.setdefault("suggested_topics", [])
    meta.setdefault("custom_group_keys", [])
    synthesis.setdefault("executive_summary", {})
    synthesis.setdefault("methodology", {})
    synthesis.setdefault("figures_and_tables", [])
    synthesis.setdefault("critical_appraisal", {"strengths": [], "limitations_and_caveats": [], "open_questions": []})
    synthesis.setdefault("resources", {"code_repos": [], "datasets_and_accessions": [], "model_weights": [], "key_references": []})
    return synthesis
