from __future__ import annotations

import re
import unicodedata


JOURNAL_ABBREVIATIONS: dict[str, str] = {
    "biorxiv": "bioRxiv",
    "medrxiv": "medRxiv",
    "arxiv": "arXiv",
    "nature": "Nature",
    "science": "Science",
    "cell": "Cell",
    "immunity": "Immunity",
    "nature biotechnology": "Nat_Biotechnol",
    "nat biotechnol": "Nat_Biotechnol",
    "nature immunology": "Nat_Immunol",
    "nat immunol": "Nat_Immunol",
    "nature methods": "Nat_Methods",
    "nat methods": "Nat_Methods",
    "nature medicine": "Nat_Med",
    "nat med": "Nat_Med",
    "nature communications": "Nat_Commun",
    "nat commun": "Nat_Commun",
    "nature genetics": "Nat_Genet",
    "nature machine intelligence": "Nat_Mach_Intell",
    "nature computational science": "Nat_Comput_Sci",
    "nature structural & molecular biology": "Nat_Struct_Mol_Biol",
    "science immunology": "Sci_Immunol",
    "sci immunol": "Sci_Immunol",
    "science translational medicine": "Sci_Transl_Med",
    "science advances": "Sci_Adv",
    "cell host & microbe": "Cell_Host_Microbe",
    "cell systems": "Cell_Syst",
    "cell reports": "Cell_Rep",
    "cell genomics": "Cell_Genom",
    "molecular cell": "Mol_Cell",
    "proceedings of the national academy of sciences": "PNAS",
    "proc natl acad sci u s a": "PNAS",
    "pnas": "PNAS",
    "journal of experimental medicine": "J_Exp_Med",
    "j exp med": "J_Exp_Med",
    "journal of immunology": "J_Immunol",
    "j immunol": "J_Immunol",
    "frontiers in immunology": "Front_Immunol",
    "annual review of immunology": "Annu_Rev_Immunol",
    "nature reviews immunology": "Nat_Rev_Immunol",
    "vaccine": "Vaccine",
    "npj vaccines": "npj_Vaccines",
    "bioinformatics": "Bioinformatics",
    "genome biology": "Genome_Biol",
    "genome research": "Genome_Res",
    "nucleic acids research": "Nucleic_Acids_Res",
    "plos computational biology": "PLOS_Comput_Biol",
    "bmc bioinformatics": "BMC_Bioinformatics",
    "elife": "eLife",
    "blood": "Blood",
    "new england journal of medicine": "NEJM",
    "the lancet": "Lancet",
    "lancet infectious diseases": "Lancet_Infect_Dis",
    "journal of clinical investigation": "J_Clin_Invest",
    "advances in neural information processing systems": "NeurIPS",
    "neurips": "NeurIPS",
    "icml": "ICML",
    "iclr": "ICLR",
}

STOP_WORDS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "is",
    "of", "on", "or", "over", "that", "the", "their", "through", "to",
    "using", "via", "with", "within", "without",
}


def _ascii_clean(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return normalized.encode("ascii", "ignore").decode("ascii")


def abbreviate_journal(journal: str | None) -> str:
    if not journal or not journal.strip():
        return "PREPRINT"
    cleaned = re.sub(r"\s+", " ", journal.strip())
    key = re.sub(r"[.,:]", "", cleaned).lower()
    if key in JOURNAL_ABBREVIATIONS:
        return JOURNAL_ABBREVIATIONS[key].upper()
    for full_name, abbr in JOURNAL_ABBREVIATIONS.items():
        if full_name in key:
            return abbr.upper()
    # Fallback: take up to 3 meaningful words and sanitize
    words = [w for w in re.split(r"[^A-Za-z0-9]+", _ascii_clean(cleaned)) if w]
    filtered = [w for w in words if w.lower() not in {"the", "of", "and", "in", "for"}]
    chosen = (filtered or words)[:3]
    return ("_".join(chosen) or "PREPRINT").upper()


def extract_first_author_last_name(authors: list[dict | str] | None) -> str:
    if not authors:
        return "Unknown"
    first = authors[0]
    name = first.get("name", "") if isinstance(first, dict) else str(first)
    name = _ascii_clean(name).strip()
    if not name:
        return "Unknown"
    if "," in name:
        last = name.split(",", 1)[0].strip()
    else:
        tokens = [t for t in re.split(r"\s+", name) if t]
        # Strip trailing suffixes like Jr., III
        while len(tokens) > 1 and tokens[-1].rstrip(".").lower() in {"jr", "sr", "ii", "iii", "iv"}:
            tokens.pop()
        last = tokens[-1] if tokens else "Unknown"
    last = re.sub(r"[^A-Za-z0-9-]", "", last)
    return last or "Unknown"


def abbreviate_title(title: str | None, max_words: int = 5) -> str:
    if not title or not title.strip():
        return "UNTITLED"
    clean = _ascii_clean(title)
    # Preserve hyphenated domain tokens like TCR-pMHC or scRNA-seq as underscore-joined
    raw_tokens = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", clean)
    meaningful: list[str] = []
    for tok in raw_tokens:
        if tok.lower() in STOP_WORDS:
            continue
        # Flatten hyphens to underscores cleanly
        sub = tok.replace("-", "_")
        meaningful.append(sub)
        if len(meaningful) >= max_words:
            break
    chosen = meaningful or raw_tokens[:max_words] or ["UNTITLED"]
    return "_".join(chosen).upper()


def build_local_pdf_filename(
    year: int | str | None,
    journal: str | None,
    authors: list[dict | str] | None,
    title: str | None,
    journal_abbreviation: str | None = None,
) -> str:
    """Format strictly as:
    YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_SHORT_TITLE.pdf
    (Journal abbreviation and short title are ALL UPPERCASE.)
    """
    yr = str(year).strip() if year else "YYYY"
    if not re.match(r"^\d{4}$", yr):
        yr = "YYYY"

    j_abbr = (
        re.sub(r"[^A-Za-z0-9_]+", "_", _ascii_clean(journal_abbreviation).strip()).strip("_").upper()
        if journal_abbreviation and journal_abbreviation.strip()
        else abbreviate_journal(journal)
    )
    last_name = extract_first_author_last_name(authors)
    short_title = abbreviate_title(title, max_words=5)

    stem = f"{yr}_{j_abbr}_{last_name}_{short_title}"
    stem = re.sub(r"_+", "_", stem).strip("_")
    # Cap length safely for filesystems
    if len(stem) > 140:
        stem = stem[:140].rstrip("_")
    return f"{stem}.pdf"
