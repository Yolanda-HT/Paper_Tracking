from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote, urlparse
import httpx

from app.config import get_settings
from app.services.filename_utils import abbreviate_journal, build_local_pdf_filename


DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.IGNORECASE)
ARXIV_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)",
    re.IGNORECASE,
)
BIORXIV_RE = re.compile(r"(?:biorxiv|medrxiv)\.org/content/(10\.\d{4,9}/[0-9.]+)(?:v\d+)?", re.IGNORECASE)

USER_AGENT = "PaperTrack/1.0 (Academic Research Library; mailto:research@papertrack.local)"


@dataclass
class ResolvedPaperMetadata:
    title: str = ""
    authors: list[dict] = field(default_factory=list)
    institutions: list[str] = field(default_factory=list)
    journal: str | None = None
    journal_abbreviation: str | None = None
    published_year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    biorxiv_id: str | None = None
    publication_url: str | None = None
    oa_pdf_urls: list[str] = field(default_factory=list)
    abstract: str | None = None
    suggested_local_filename: str = ""

    def finalize_filename(self) -> None:
        if not self.journal_abbreviation and self.journal:
            self.journal_abbreviation = abbreviate_journal(self.journal)
        self.suggested_local_filename = build_local_pdf_filename(
            year=self.published_year,
            journal=self.journal,
            authors=self.authors,
            title=self.title,
            journal_abbreviation=self.journal_abbreviation,
        )


def extract_identifiers(raw_input: str) -> dict[str, str | None]:
    text = raw_input.strip()
    doi: str | None = None
    arxiv_id: str | None = None
    biorxiv_id: str | None = None
    direct_url: str | None = text if text.startswith(("http://", "https://")) else None

    m_arxiv = ARXIV_RE.search(text)
    if m_arxiv:
        arxiv_id = m_arxiv.group(1)

    m_bio = BIORXIV_RE.search(text)
    if m_bio:
        doi = m_bio.group(1).rstrip(".,)")
        biorxiv_id = doi.split("/", 1)[-1]

    if not doi:
        m_doi = DOI_RE.search(text)
        if m_doi:
            doi = m_doi.group(1).rstrip(".,;)]")
            if doi.startswith(("10.1101/", "10.64898/")):
                biorxiv_id = doi.split("/", 1)[-1]

    return {
        "doi": doi,
        "arxiv_id": arxiv_id,
        "biorxiv_id": biorxiv_id,
        "url": direct_url,
    }


def _dedupe_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        clean = item.strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
    return out


async def _fetch_arxiv(arxiv_id: str, client: httpx.AsyncClient) -> ResolvedPaperMetadata | None:
    clean_id = re.sub(r"v\d+$", "", arxiv_id)
    url = f"https://export.arxiv.org/api/query?id_list={quote(clean_id)}"
    resp = await client.get(url)
    if resp.status_code != 200:
        return None
    root = ET.fromstring(resp.text)
    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    entry = root.find("atom:entry", ns)
    if entry is None:
        return None
    title_el = entry.find("atom:title", ns)
    title = re.sub(r"\s+", " ", (title_el.text or "").strip()) if title_el is not None else ""
    if not title:
        return None

    authors: list[dict] = []
    institutions: list[str] = []
    for author_el in entry.findall("atom:author", ns):
        name_el = author_el.find("atom:name", ns)
        aff_els = author_el.findall("arxiv:affiliation", ns)
        affs = [a.text.strip() for a in aff_els if a.text and a.text.strip()]
        institutions.extend(affs)
        if name_el is not None and name_el.text:
            authors.append({"name": name_el.text.strip(), "institutions": affs, "is_corresponding": False})

    pub_el = entry.find("atom:published", ns)
    year = int(pub_el.text[:4]) if pub_el is not None and pub_el.text and pub_el.text[:4].isdigit() else None
    doi_el = entry.find("arxiv:doi", ns)
    doi = doi_el.text.strip() if doi_el is not None and doi_el.text else None
    summary_el = entry.find("atom:summary", ns)
    abstract = re.sub(r"\s+", " ", (summary_el.text or "").strip()) if summary_el is not None else None

    meta = ResolvedPaperMetadata(
        title=title,
        authors=authors,
        institutions=_dedupe_preserve(institutions),
        journal="arXiv",
        journal_abbreviation="arXiv",
        published_year=year,
        doi=doi,
        arxiv_id=arxiv_id,
        publication_url=f"https://arxiv.org/abs/{arxiv_id}",
        oa_pdf_urls=[f"https://arxiv.org/pdf/{arxiv_id}.pdf"],
        abstract=abstract,
    )
    meta.finalize_filename()
    return meta


async def _fetch_openalex_by_doi(doi: str, client: httpx.AsyncClient) -> ResolvedPaperMetadata | None:
    url = f"https://api.openalex.org/works/https://doi.org/{quote(doi, safe='/')}"
    resp = await client.get(url)
    if resp.status_code != 200:
        return None
    return _parse_openalex_work(resp.json(), fallback_doi=doi)


async def _search_openalex_by_title(title: str, client: httpx.AsyncClient) -> ResolvedPaperMetadata | None:
    if not title or len(title.strip()) < 8:
        return None
    resp = await client.get(
        "https://api.openalex.org/works",
        params={"search": title.strip(), "per-page": 3},
    )
    if resp.status_code != 200:
        return None
    results = resp.json().get("results") or []
    target_norm = re.sub(r"[^a-z0-9]+", "", title.lower())
    for work in results:
        cand_title = work.get("title") or ""
        cand_norm = re.sub(r"[^a-z0-9]+", "", cand_title.lower())
        if cand_norm and (cand_norm == target_norm or target_norm[:40] in cand_norm or cand_norm[:40] in target_norm):
            return _parse_openalex_work(work)
    return None


def _parse_openalex_work(work: dict, fallback_doi: str | None = None) -> ResolvedPaperMetadata:
    title = (work.get("title") or "").strip()
    raw_doi = work.get("doi") or ""
    doi = raw_doi.replace("https://doi.org/", "").replace("http://doi.org/", "").strip() or fallback_doi
    year = work.get("publication_year")

    primary_loc = work.get("primary_location") or {}
    source = primary_loc.get("source") or {}
    journal = source.get("display_name")

    authors: list[dict] = []
    institutions: list[str] = []
    for auth in work.get("authorships") or []:
        author_obj = auth.get("author") or {}
        name = (author_obj.get("display_name") or "").strip()
        insts = [
            inst.get("display_name", "").strip()
            for inst in (auth.get("institutions") or [])
            if inst.get("display_name")
        ]
        institutions.extend(insts)
        if name:
            authors.append(
                {
                    "name": name,
                    "institutions": _dedupe_preserve(insts),
                    "is_corresponding": bool(auth.get("is_corresponding")),
                }
            )

    oa_pdf_urls: list[str] = []
    for loc in [work.get("best_oa_location"), primary_loc, *(work.get("locations") or [])]:
        if isinstance(loc, dict):
            pdf_url = loc.get("pdf_url")
            if pdf_url and pdf_url not in oa_pdf_urls:
                oa_pdf_urls.append(pdf_url)
    oa_info = work.get("open_access") or {}
    if oa_info.get("oa_url") and oa_info["oa_url"] not in oa_pdf_urls:
        oa_pdf_urls.append(oa_info["oa_url"])

    pub_url = (
        f"https://doi.org/{doi}"
        if doi
        else (primary_loc.get("landing_page_url") or work.get("id"))
    )

    biorxiv_id = None
    if doi and doi.startswith(("10.1101/", "10.64898/")):
        biorxiv_id = doi.split("/", 1)[-1]
        if not journal:
            journal = "bioRxiv"
        oa_pdf_urls.append(f"https://www.biorxiv.org/content/{doi}.full.pdf")

    meta = ResolvedPaperMetadata(
        title=title,
        authors=authors,
        institutions=_dedupe_preserve(institutions),
        journal=journal,
        journal_abbreviation=abbreviate_journal(journal) if journal else None,
        published_year=int(year) if isinstance(year, int) else None,
        doi=doi,
        biorxiv_id=biorxiv_id,
        publication_url=pub_url,
        oa_pdf_urls=_dedupe_preserve(oa_pdf_urls),
    )
    meta.finalize_filename()
    return meta


async def _fetch_crossref_by_doi(doi: str, client: httpx.AsyncClient) -> ResolvedPaperMetadata | None:
    url = f"https://api.crossref.org/works/{quote(doi, safe='/')}"
    resp = await client.get(url)
    if resp.status_code != 200:
        return None
    msg = resp.json().get("message") or {}
    return _parse_crossref_message(msg, fallback_doi=doi)


async def _search_crossref_by_title(title: str, client: httpx.AsyncClient) -> ResolvedPaperMetadata | None:
    if not title or len(title.strip()) < 8:
        return None
    resp = await client.get(
        "https://api.crossref.org/works",
        params={"query.title": title.strip(), "rows": 3},
    )
    if resp.status_code != 200:
        return None
    items = (resp.json().get("message") or {}).get("items") or []
    target_norm = re.sub(r"[^a-z0-9]+", "", title.lower())
    for item in items:
        cand_title = " ".join(item.get("title") or [])
        cand_norm = re.sub(r"[^a-z0-9]+", "", cand_title.lower())
        if cand_norm and (cand_norm == target_norm or target_norm[:40] in cand_norm or cand_norm[:40] in target_norm):
            return _parse_crossref_message(item)
    return None


def _parse_crossref_message(msg: dict, fallback_doi: str | None = None) -> ResolvedPaperMetadata:
    title = " ".join(msg.get("title") or []).strip()
    doi = (msg.get("DOI") or fallback_doi or "").strip() or None
    journal_list = msg.get("container-title") or msg.get("institution") or []
    journal = None
    if journal_list:
        first_j = journal_list[0]
        journal = first_j.get("name") if isinstance(first_j, dict) else str(first_j)
    if not journal and msg.get("publisher") and "cold spring harbor" in str(msg.get("publisher")).lower():
        journal = "bioRxiv"

    year = None
    for date_key in ("published-print", "published-online", "issued", "created", "posted"):
        parts = (msg.get(date_key) or {}).get("date-parts")
        if parts and parts[0] and isinstance(parts[0][0], int):
            year = parts[0][0]
            break

    authors: list[dict] = []
    institutions: list[str] = []
    for auth in msg.get("author") or []:
        given = (auth.get("given") or "").strip()
        family = (auth.get("family") or "").strip()
        name = f"{given} {family}".strip() or (auth.get("name") or "").strip()
        affs = [a.get("name", "").strip() for a in (auth.get("affiliation") or []) if a.get("name")]
        institutions.extend(affs)
        if name:
            authors.append({"name": name, "institutions": _dedupe_preserve(affs), "is_corresponding": False})

    oa_pdf_urls: list[str] = []
    for link in msg.get("link") or []:
        if "pdf" in str(link.get("content-type", "")).lower() and link.get("URL"):
            oa_pdf_urls.append(link["URL"])
    if doi and doi.startswith(("10.1101/", "10.64898/")):
        oa_pdf_urls.append(f"https://www.biorxiv.org/content/{doi}.full.pdf")

    pub_url = msg.get("URL") or (f"https://doi.org/{doi}" if doi else None)
    meta = ResolvedPaperMetadata(
        title=title,
        authors=authors,
        institutions=_dedupe_preserve(institutions),
        journal=journal,
        journal_abbreviation=abbreviate_journal(journal) if journal else None,
        published_year=year,
        doi=doi,
        biorxiv_id=doi.split("/", 1)[-1] if doi and doi.startswith(("10.1101/", "10.64898/")) else None,
        publication_url=pub_url,
        oa_pdf_urls=_dedupe_preserve(oa_pdf_urls),
    )
    meta.finalize_filename()
    return meta


async def resolve_from_link_or_id(raw_input: str) -> ResolvedPaperMetadata:
    """Resolve paper metadata & open-access PDF URLs from a URL, DOI, arXiv ID, or bioRxiv link."""
    ids = extract_identifiers(raw_input)
    headers = {"User-Agent": USER_AGENT}
    meta: ResolvedPaperMetadata | None = None

    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        if ids["arxiv_id"]:
            meta = await _fetch_arxiv(ids["arxiv_id"], client)

        if not meta and ids["doi"]:
            # Try OpenAlex first (richer affiliations + OA PDF URLs), fallback/merge Crossref
            oa_meta = await _fetch_openalex_by_doi(ids["doi"], client)
            cr_meta = await _fetch_crossref_by_doi(ids["doi"], client)
            if oa_meta and cr_meta:
                meta = oa_meta
                if not meta.journal and cr_meta.journal:
                    meta.journal = cr_meta.journal
                if not meta.published_year and cr_meta.published_year:
                    meta.published_year = cr_meta.published_year
                if not meta.institutions and cr_meta.institutions:
                    meta.institutions = cr_meta.institutions
                meta.oa_pdf_urls = _dedupe_preserve(meta.oa_pdf_urls + cr_meta.oa_pdf_urls)
                meta.finalize_filename()
            else:
                meta = oa_meta or cr_meta

        # If arbitrary URL was pasted without a recognized DOI/arXiv in the URL itself,
        # check if it's a direct PDF or scrape DOI/citation meta tags lightly
        if not meta and ids["url"]:
            url = ids["url"]
            parsed = urlparse(url)
            oa_urls = [url] if url.lower().endswith(".pdf") else []
            scraped_doi: str | None = None
            scraped_title: str | None = None
            try:
                resp = await client.get(url)
                ctype = resp.headers.get("content-type", "").lower()
                if "application/pdf" in ctype or resp.content[:5] == b"%PDF-":
                    oa_urls.insert(0, str(resp.url))
                elif "text/html" in ctype:
                    html = resp.text[:150_000]
                    m_meta_doi = re.search(
                        r'name=["\']citation_doi["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE
                    )
                    if m_meta_doi:
                        scraped_doi = m_meta_doi.group(1).strip()
                    m_pdf = re.search(
                        r'name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE
                    )
                    if m_pdf:
                        oa_urls.append(m_pdf.group(1).strip())
                    m_title = re.search(
                        r'name=["\']citation_title["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE
                    ) or re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
                    if m_title:
                        scraped_title = re.sub(r"\s+", " ", m_title.group(1)).strip()
            except Exception:
                pass

            if scraped_doi:
                meta = await _fetch_openalex_by_doi(scraped_doi, client) or await _fetch_crossref_by_doi(
                    scraped_doi, client
                )
            if meta:
                meta.oa_pdf_urls = _dedupe_preserve(oa_urls + meta.oa_pdf_urls)
                if not meta.publication_url:
                    meta.publication_url = url
            else:
                meta = ResolvedPaperMetadata(
                    title=scraped_title or parsed.path.rsplit("/", 1)[-1] or url,
                    publication_url=url,
                    oa_pdf_urls=_dedupe_preserve(oa_urls),
                )
                meta.finalize_filename()

    if not meta:
        meta = ResolvedPaperMetadata(
            title=raw_input.strip(),
            doi=ids["doi"],
            arxiv_id=ids["arxiv_id"],
            biorxiv_id=ids["biorxiv_id"],
            publication_url=ids["url"] or (f"https://doi.org/{ids['doi']}" if ids["doi"] else None),
        )
        if ids["doi"] and ids["doi"].startswith(("10.1101/", "10.64898/")):
            meta.journal = "bioRxiv"
            meta.oa_pdf_urls = [f"https://www.biorxiv.org/content/{ids['doi']}.full.pdf"]
        meta.finalize_filename()

    return meta


async def reverse_lookup_publication(
    *,
    doi: str | None = None,
    arxiv_id: str | None = None,
    title: str | None = None,
) -> ResolvedPaperMetadata | None:
    """Given extracted metadata from a local PDF, find its canonical publication link & verified metadata."""
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        if arxiv_id:
            found = await _fetch_arxiv(arxiv_id, client)
            if found:
                return found
        if doi:
            found = await _fetch_openalex_by_doi(doi, client) or await _fetch_crossref_by_doi(doi, client)
            if found:
                return found
        if title:
            found = await _search_openalex_by_title(title, client) or await _search_crossref_by_title(title, client)
            if found:
                return found
    return None


async def try_download_open_access_pdf(pdf_urls: list[str]) -> tuple[bytes | None, str]:
    """Attempt to fetch an open-access PDF strictly into memory. Returns (pdf_bytes, message)."""
    if not pdf_urls:
        return None, "No open-access PDF URL found (likely paywalled). Upload the PDF manually to analyze."

    max_bytes = get_settings().max_pdf_bytes
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,*/*;q=0.8",
    }

    last_error = "Unable to download open-access PDF."
    async with httpx.AsyncClient(headers=headers, timeout=35.0, follow_redirects=True) as client:
        for url in pdf_urls:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    last_error = f"HTTP {resp.status_code} from {urlparse(url).netloc} (likely paywalled or restricted)."
                    continue
                data = resp.content
                if len(data) > max_bytes:
                    last_error = f"PDF exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
                    continue
                if data[:5] == b"%PDF-":
                    return data, f"Downloaded open-access PDF ephemerally from {urlparse(url).netloc}."
                last_error = f"Response from {urlparse(url).netloc} was not a PDF (likely paywall/HTML landing page)."
            except Exception as exc:
                last_error = f"Download failed from {urlparse(url).netloc}: {exc}"

    return None, f"{last_error} Please upload the PDF manually to run Gemini breakdown."
