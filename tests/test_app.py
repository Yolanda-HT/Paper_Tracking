from __future__ import annotations

import base64
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth import bootstrap_admin_if_needed
from app.config import get_settings
from app.database import Base, get_db
from app.main import app
from app.services.filename_utils import build_local_pdf_filename
from app.services.pdf_figures import extract_figure_pages_png
from app.storage import figure_storage


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    # Isolate settings, DB, and storage in tmp_path so tests never depend on local .env or data/
    settings = get_settings()
    monkeypatch.setattr(settings, "admin_email", "admin@papertrack.local")
    monkeypatch.setattr(settings, "admin_password", "papertrack-dev-admin")
    monkeypatch.setattr(settings, "admin_name", "Admin")
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_service_role_key", "")

    db_file = tmp_path / "test.db"
    test_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    db = TestingSession()
    bootstrap_admin_if_needed(db)
    db.close()

    def override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(figure_storage, "data_root", tmp_path / "data")
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_standardized_local_pdf_filename():
    fn = build_local_pdf_filename(
        year=2026,
        journal="bioRxiv",
        authors=[{"name": "Liu Daisy Liu"}],
        title="Functional Pairing of TCR-peptide-MHC Interactomes by Single-cell Clonal Expansion",
    )
    assert fn == "2026_BIORXIV_Liu_FUNCTIONAL_PAIRING_TCR_PEPTIDE_MHC_INTERACTOMES_SINGLE_CELL.pdf"

    fn2 = build_local_pdf_filename(
        year=2025,
        journal="Nature Biotechnology",
        authors=[{"name": "Kohlgruber, A.C."}],
        title="High-throughput discovery of MHC class I- and II-restricted T cell epitopes",
    )
    assert fn2.startswith("2025_NAT_BIOTECHNOL_Kohlgruber_HIGH_THROUGHPUT_")
    assert fn2.endswith(".pdf")


def test_auth_gate_and_invite_only_registration(client: TestClient):
    # Everything private must return 401 when logged out
    assert client.get("/api/papers").status_code == 401
    assert client.get("/api/groups").status_code == 401
    assert client.get("/api/figures/fake-id/Fig1.png").status_code == 401
    assert client.get("/api/admin/invites").status_code == 401

    # Public signup with fake invite code is blocked
    bad_reg = client.post(
        "/api/auth/register",
        json={
            "email": "intruder@example.com",
            "display_name": "Intruder",
            "password": "password123",
            "invite_code": "PT-FAKECODE",
        },
    )
    assert bad_reg.status_code == 403

    # Admin logs in and creates a single-use invite
    res = _login(client, "admin@papertrack.local", "papertrack-dev-admin")
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "admin"

    inv_res = client.post("/api/admin/invites", json={"label": "For Alice", "max_uses": 1, "expires_days": 7})
    assert inv_res.status_code == 200
    code = inv_res.json()["invite"]["code"]

    # Logout admin and register Alice using invite code
    client.post("/api/auth/logout")
    reg_res = client.post(
        "/api/auth/register",
        json={
            "email": "alice@lab.edu",
            "display_name": "Dr. Alice",
            "password": "strongpassword123",
            "invite_code": code,
        },
    )
    assert reg_res.status_code == 200
    assert reg_res.json()["user"]["display_name"] == "Dr. Alice"
    assert reg_res.json()["user"]["role"] == "member"

    # Member cannot access admin routes
    assert client.get("/api/admin/invites").status_code == 403

    # Reusing a single-use invite must fail
    client.post("/api/auth/logout")
    reuse = client.post(
        "/api/auth/register",
        json={
            "email": "bob@lab.edu",
            "display_name": "Bob",
            "password": "strongpassword123",
            "invite_code": code,
        },
    )
    assert reuse.status_code == 403


def test_papers_group_keys_private_figures_notes_comments_and_permissions(client: TestClient):
    # Admin creates invite for Alice
    assert _login(client, "admin@papertrack.local", "papertrack-dev-admin").status_code == 200
    inv_code = client.post("/api/admin/invites", json={"label": "Alice", "max_uses": 2}).json()["invite"]["code"]

    # Create and edit a custom group key
    grp_res = client.post(
        "/api/groups",
        json={"name": "TCR_Deorphanization", "description": "TCR-pMHC projects", "color": "#4f46e5"},
    )
    assert grp_res.status_code == 200
    grp_id = grp_res.json()["group"]["id"]

    edit_grp = client.patch(
        f"/api/groups/{grp_id}",
        json={"name": "TCR_Deorphanization_v2", "description": "Updated desc", "color": "#0ea5e9"},
    )
    assert edit_grp.status_code == 200
    assert edit_grp.json()["group"]["name"] == "TCR_Deorphanization_v2"
    assert edit_grp.json()["group"]["color"] == "#0ea5e9"

    # Import synthesis with a 1x1 PNG figure
    tiny_png_b64 = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfeA\xe2&\x05\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")

    imp = client.post(
        "/api/papers/import-synthesis",
        json={
            "synthesis": {
                "metadata": {
                    "title": "Functional Pairing of TCR-pMHC Interactomes",
                    "authors": [{"name": "Liu Daisy Liu", "institutions": ["Stanford University"], "is_corresponding": False}],
                    "journal": "bioRxiv",
                    "year": 2026,
                    "doi": "10.64898/2026.08.18.745550",
                    "paper_type": "hybrid",
                    "domain_tags": ["Immunology", "NGS"],
                    "suggested_topics": ["LINC-seq"],
                },
                "executive_summary": {"tldr": "LINC-seq pairs TCR-pMHC functionally."},
                "figures_and_tables": [
                    {
                        "id": "Figure 1",
                        "kind": "figure",
                        "page_number": 20,
                        "image_path": "Fig1.png",
                        "title": "LINC-seq Overview",
                        "goal_and_takeaway": "Shows daughter-cell trans signaling.",
                        "experiment_design": "Jurkat SPCs",
                        "results": ">95% accuracy",
                    }
                ],
            },
            "group_key_ids": [grp_id],
            "figures_base64": {"Fig1.png": tiny_png_b64},
        },
    )
    assert imp.status_code == 200
    paper = imp.json()["paper"]
    paper_id = paper["id"]
    assert paper["uploaded_by_name"] == "Admin"
    assert paper["suggested_local_filename"].startswith("2026_BIORXIV_Liu_FUNCTIONAL_PAIRING_")
    assert paper["paper_code"] == paper["suggested_local_filename"][:-4]
    fig_url = paper["synthesis"]["figures_and_tables"][0]["image_url"]
    assert fig_url.startswith(f"/api/figures/{paper_id}/")

    # Authenticated user CAN fetch the private figure PNG
    fig_resp = client.get(fig_url)
    assert fig_resp.status_code == 200
    assert fig_resp.headers["content-type"] == "image/png"

    # Admin adds 1 private note and 1 shared note
    client.post(f"/api/papers/{paper_id}/notes", json={"title": "Private Admin Note", "content_md": "Secret", "is_shared": False})
    client.post(f"/api/papers/{paper_id}/notes", json={"title": "Shared Lab Note", "content_md": "Team visible", "is_shared": True})

    # Logout: figure PNG MUST now be blocked (401)!
    client.post("/api/auth/logout")
    assert client.get(fig_url).status_code == 401

    # Register Alice
    assert client.post(
        "/api/auth/register",
        json={"email": "alice@lab.edu", "display_name": "Dr. Alice", "password": "strongpassword123", "invite_code": inv_code},
    ).status_code == 200

    # Alice can filter by custom group key AND by author, and see shared note (NOT private note!)
    lib = client.get(f"/api/papers?group_key={grp_id}").json()
    assert len(lib["papers"]) == 1
    by_author = client.get("/api/papers?author=Liu").json()
    assert len(by_author["papers"]) == 1
    by_other = client.get("/api/papers?author=Nonexistent").json()
    assert len(by_other["papers"]) == 0

    detail = client.get(f"/api/papers/{paper_id}").json()["paper"]
    note_titles = [n["title"] for n in detail["notes"]]
    assert "Shared Lab Note" in note_titles
    assert "Private Admin Note" not in note_titles

    # Alice posts an attributed comment anchored to Figure 1, then replies to it
    c_res = client.post(
        f"/api/papers/{paper_id}/comments",
        json={"section_ref": "Figure 1", "body_md": "Love the SPC expansion design!"},
    )
    assert c_res.status_code == 200
    parent_cid = c_res.json()["comment"]["id"]
    assert c_res.json()["comment"]["author_name"] == "Dr. Alice"
    assert c_res.json()["comment"]["section_ref"] == "Figure 1"

    r_res = client.post(
        f"/api/papers/{paper_id}/comments",
        json={"parent_id": parent_cid, "body_md": "Agreed—10 kHz encapsulation is super fast!"},
    )
    assert r_res.status_code == 200
    assert r_res.json()["comment"]["parent_id"] == parent_cid
    assert r_res.json()["comment"]["section_ref"] == "Figure 1"

    # Verify per-paper local folder structure: data/<folder>/figures/ and comments.md
    folder_stem = paper["suggested_local_filename"][:-4]
    paper_dir = figure_storage.data_root / folder_stem
    assert (paper_dir / "figures" / "Fig1.png").exists()
    comments_md = (paper_dir / "comments.md").read_text(encoding="utf-8")
    assert "Love the SPC expansion design!" in comments_md
    assert "> **Reply by Dr. Alice**" in comments_md

    # Removing an assigned group key works cleanly
    rm_grp = client.delete(f"/api/papers/{paper_id}/groups/{grp_id}")
    assert rm_grp.status_code == 200
    assert rm_grp.json()["paper"]["group_keys"] == []

    # Alice highlights text, marks a paragraph read, and sets her reading status to "done"
    hl_res = client.post(
        f"/api/papers/{paper_id}/highlights",
        json={"section_key": "summary", "quote": "LINC-seq pairs TCR-pMHC functionally.", "color": "green"},
    )
    assert hl_res.status_code == 200
    hl_id = hl_res.json()["highlight"]["id"]
    assert hl_res.json()["highlight"]["author_name"] == "Dr. Alice"

    rb_res = client.post(
        f"/api/papers/{paper_id}/read-blocks/toggle",
        json={"block_key": "summary:s0:p0", "read": True},
    )
    assert rb_res.status_code == 200
    assert "summary:s0:p0" in rb_res.json()["read_blocks"]

    st_res = client.patch(f"/api/papers/{paper_id}", json={"reading_status": "done"})
    assert st_res.status_code == 200
    assert st_res.json()["paper"]["reading_status"] == "done"

    # Alice posts an inline text comment with a quote; Admin (another user) must see it and can reply
    tc_res = client.post(
        f"/api/papers/{paper_id}/comments",
        json={
            "section_ref": "TL;DR",
            "quote": "LINC-seq pairs TCR-pMHC functionally.",
            "body_md": "Does this work for class II pMHC as well?",
        },
    )
    assert tc_res.status_code == 200
    tc_id = tc_res.json()["comment"]["id"]
    assert tc_res.json()["comment"]["quote"] == "LINC-seq pairs TCR-pMHC functionally."

    # Verify strict per-user isolation for highlights/read/status, while shared text comments ARE visible to Admin
    client.post("/api/auth/logout")
    assert _login(client, "admin@papertrack.local", "papertrack-dev-admin").status_code == 200
    admin_lib = client.get("/api/papers").json()["papers"][0]
    assert admin_lib["read_progress"]["read_count"] == 0
    assert admin_lib["read_progress"]["total_count"] == 4
    assert admin_lib["read_progress"]["percent"] == 0
    admin_view = client.get(f"/api/papers/{paper_id}").json()["paper"]
    assert admin_view["highlights"] == []
    assert admin_view["read_blocks"] == []
    assert admin_view["reading_status"] == "to_read"
    assert client.delete(f"/api/highlights/{hl_id}").status_code == 403
    shared_tc = [c for c in admin_view["comments"] if c["id"] == tc_id]
    assert len(shared_tc) == 1
    assert shared_tc[0]["quote"] == "LINC-seq pairs TCR-pMHC functionally."
    assert shared_tc[0]["author_name"] == "Dr. Alice"

    # Admin replies to Alice's inline text comment
    tc_reply = client.post(
        f"/api/papers/{paper_id}/comments",
        json={"parent_id": tc_id, "body_md": "Yes, both MHC-I and MHC-II!"},
    )
    assert tc_reply.status_code == 200
    assert tc_reply.json()["comment"]["parent_id"] == tc_id
    assert tc_reply.json()["comment"]["quote"] is None

    # Log back in as Alice to confirm her state persisted and she sees Admin's reply to her text comment
    client.post("/api/auth/logout")
    assert _login(client, "alice@lab.edu", "strongpassword123").status_code == 200
    alice_lib = client.get("/api/papers").json()["papers"][0]
    assert alice_lib["read_progress"]["read_count"] == 1
    assert alice_lib["read_progress"]["total_count"] == 4
    assert alice_lib["read_progress"]["percent"] == 25
    alice_view = client.get(f"/api/papers/{paper_id}").json()["paper"]
    assert any(c["parent_id"] == tc_id and c["author_name"] == "Admin" for c in alice_view["comments"])
    comments_md_after = (paper_dir / "comments.md").read_text(encoding="utf-8")
    assert '> **Quoted text:** "LINC-seq pairs TCR-pMHC functionally."' in comments_md_after
    assert "Yes, both MHC-I and MHC-II!" in comments_md_after
    assert len(alice_view["highlights"]) == 1
    assert "summary:s0:p0" in alice_view["read_blocks"]
    assert alice_view["reading_status"] == "done"
    assert client.delete(f"/api/highlights/{hl_id}").status_code == 200
    rb_un = client.post(
        f"/api/papers/{paper_id}/read-blocks/bulk",
        json={"block_keys": ["summary:s0:p0"], "read": False},
    )
    assert rb_un.status_code == 200
    assert rb_un.json()["read_blocks"] == []

    # Alice submits a user correction to AI-generated text; both Alice and Admin see it with Alice's attribution
    cor_res = client.put(
        f"/api/papers/{paper_id}/corrections",
        json={
            "field_path": "executive_summary.tldr",
            "corrected_text": "LINC-seq functionally pairs TCR-pMHC libraries with >95% accuracy.",
            "original_text": "LINC-seq pairs TCR-pMHC functionally.",
        },
    )
    assert cor_res.status_code == 200
    cor = cor_res.json()["correction"]
    assert cor["author_name"] == "Dr. Alice"
    assert cor["field_path"] == "executive_summary.tldr"
    assert cor["corrected_text"] == "LINC-seq functionally pairs TCR-pMHC libraries with >95% accuracy."

    detail_with_cor = client.get(f"/api/papers/{paper_id}").json()["paper"]
    assert "executive_summary.tldr" in detail_with_cor["corrections"]
    assert detail_with_cor["corrections"]["executive_summary.tldr"]["author_name"] == "Dr. Alice"

    # Alice can revert her own correction back to AI original
    rev_res = client.delete(f"/api/papers/{paper_id}/corrections?field_path=executive_summary.tldr")
    assert rev_res.status_code == 200
    detail_after_rev = client.get(f"/api/papers/{paper_id}").json()["paper"]
    assert "executive_summary.tldr" not in detail_after_rev["corrections"]

    # Deep Dives: add root conceptual DD-1 + nested DD-1.1, verify local sync, library count, and cascade delete
    dd1 = client.post(
        f"/api/papers/{paper_id}/deep-dives",
        json={
            "mode": "conceptual",
            "question": "How well does TCR affinity translate to NFAT signaling?",
            "answer": "Non-linearly with an optimal affinity window around 1-5 uM.",
            "paper_connection": "Relevant to Figure 1.",
            "anchor_sections": ["Figure 1"],
        },
    )
    assert dd1.status_code == 200
    assert dd1.json()["entry"]["id"] == "DD-1"

    dd11 = client.post(
        f"/api/papers/{paper_id}/deep-dives",
        json={
            "mode": "paper_audit",
            "parent_id": "DD-1",
            "chained_from": ["DD-1"],
            "verdict": "Explicitly Reported",
            "question": "What accuracy did the paper report?",
            "answer": "Up to 95% accuracy in pooled libraries.",
        },
    )
    assert dd11.status_code == 200
    assert dd11.json()["entry"]["id"] == "DD-1.1"
    assert (paper_dir / "deep_dives.json").exists()
    assert (paper_dir / "deep_dives.md").exists()

    lib_dd = client.get("/api/papers").json()["papers"][0]
    assert lib_dd["deep_dive_count"] == 2
    detail_dd = client.get(f"/api/papers/{paper_id}").json()["paper"]
    assert [e["id"] for e in detail_dd["deep_dives"]] == ["DD-1", "DD-1.1"]

    # Deleting parent DD-1 cascades to DD-1.1
    del_dd = client.delete(f"/api/papers/{paper_id}/deep-dives/DD-1")
    assert del_dd.status_code == 200
    assert del_dd.json()["deep_dives"] == []

    # Local PDF serving works when authenticated (and fails 401 when logged out)
    figure_storage.save_local_pdf(folder_stem, b"%PDF-1.4 dummy local pdf")
    pdf_resp = client.get(f"/api/papers/{paper_id}/local-pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"

    # Alice CANNOT delete Admin's paper (403)
    assert client.delete(f"/api/papers/{paper_id}").status_code == 403


def test_pdf_sharing_and_admin_topic_group_permissions(client: TestClient):
    tiny_png_b64 = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfeA\xe2&\x05\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")

    # Admin creates invite for Alice and Bob
    assert _login(client, "admin@papertrack.local", "papertrack-dev-admin").status_code == 200
    inv_code = client.post("/api/admin/invites", json={"label": "Team", "max_uses": 2}).json()["invite"]["code"]

    # Create two group keys: RePLiCA and Fertility
    g_rep = client.post("/api/groups", json={"name": "RePLiCA", "color": "#4f46e5"}).json()["group"]["id"]
    g_fert = client.post("/api/groups", json={"name": "Fertility", "color": "#ec4899"}).json()["group"]["id"]

    # Import Paper A (RePLiCA / LINC-seq) and Paper B (Fertility / IVF Protocol)
    p_a = client.post(
        "/api/papers/import-synthesis",
        json={
            "synthesis": {
                "metadata": {
                    "title": "LINC-seq TCR Pairing Paper",
                    "authors": [{"name": "Liu"}],
                    "journal": "bioRxiv",
                    "year": 2026,
                    "suggested_topics": ["LINC-seq"],
                },
                "executive_summary": {"tldr": "Public team paper."},
                "figures_and_tables": [{"id": "Figure 1", "title": "Fig 1", "image_path": "Fig1.png"}],
            },
            "group_key_ids": [g_rep],
            "figures_base64": {"Fig1.png": tiny_png_b64},
        },
    ).json()["paper"]

    p_b = client.post(
        "/api/papers/import-synthesis",
        json={
            "synthesis": {
                "metadata": {
                    "title": "IVF Antagonist Protocol Study",
                    "authors": [{"name": "Smith"}],
                    "journal": "Fertility and Sterility",
                    "year": 2025,
                    "suggested_topics": ["IVF Protocol"],
                },
                "executive_summary": {"tldr": "Restricted topic paper."},
                "figures_and_tables": [{"id": "Figure 1", "title": "Fig 1", "image_path": "Fig1.png"}],
            },
            "group_key_ids": [g_fert],
            "figures_base64": {"Fig1.png": tiny_png_b64},
        },
    ).json()["paper"]

    # Attach shared PDFs to both papers via POST /api/papers/{id}/pdf
    up_a = client.post(
        f"/api/papers/{p_a['id']}/pdf",
        files={"file": ("paper_a.pdf", b"%PDF-1.4 paper A content", "application/pdf")},
    )
    assert up_a.status_code == 200
    assert up_a.json()["paper"]["has_pdf"] is True

    up_b = client.post(
        f"/api/papers/{p_b['id']}/pdf",
        files={"file": ("paper_b.pdf", b"%PDF-1.4 paper B content", "application/pdf")},
    )
    assert up_b.status_code == 200
    assert up_b.json()["paper"]["has_pdf"] is True

    # Register Alice and Bob
    client.post("/api/auth/logout")
    alice = client.post(
        "/api/auth/register",
        json={"email": "alice2@lab.edu", "display_name": "Alice", "password": "strongpassword123", "invite_code": inv_code},
    ).json()["user"]
    client.post("/api/auth/logout")
    bob = client.post(
        "/api/auth/register",
        json={"email": "bob2@lab.edu", "display_name": "Bob", "password": "strongpassword123", "invite_code": inv_code},
    ).json()["user"]

    # Non-admin cannot access admin permissions routes
    assert client.get("/api/admin/permissions").status_code == 403

    # Logged-out user cannot download shared PDF
    client.post("/api/auth/logout")
    assert client.get(f"/api/papers/{p_a['id']}/pdf").status_code == 401

    # Admin restricts topic "IVF Protocol" to Alice ONLY
    assert _login(client, "admin@papertrack.local", "papertrack-dev-admin").status_code == 200
    perm_resp = client.put(
        "/api/admin/permissions",
        json={
            "scope_type": "topic",
            "scope_value": "IVF Protocol",
            "display_label": "IVF Protocol",
            "is_restricted": True,
            "allowed_user_ids": [alice["id"]],
        },
    )
    assert perm_resp.status_code == 200
    assert perm_resp.json()["rule"]["is_restricted"] is True

    # Bob can see Paper A + download its shared PDF, but Paper B + its PDF/figures/comments are strictly 403/hidden
    client.post("/api/auth/logout")
    assert _login(client, "bob2@lab.edu", "strongpassword123").status_code == 200
    bob_lib = client.get("/api/papers").json()
    assert [p["id"] for p in bob_lib["papers"]] == [p_a["id"]]
    assert "IVF Protocol" not in bob_lib["facets"]["topics"]
    assert client.get(f"/api/papers/{p_a['id']}/pdf").status_code == 200
    assert client.get(f"/api/papers/{p_b['id']}").status_code == 403
    assert client.get(f"/api/papers/{p_b['id']}/pdf").status_code == 403
    assert client.get(f"/api/figures/{p_b['id']}/Fig1.png").status_code == 403
    assert client.post(f"/api/papers/{p_b['id']}/comments", json={"body_md": "sneak"}).status_code == 403

    # Alice IS allowed on "IVF Protocol" -> sees both papers and can open Paper B's shared PDF & figures
    client.post("/api/auth/logout")
    assert _login(client, "alice2@lab.edu", "strongpassword123").status_code == 200
    alice_lib = client.get("/api/papers").json()
    assert {p["id"] for p in alice_lib["papers"]} == {p_a["id"], p_b["id"]}
    assert client.get(f"/api/papers/{p_b['id']}/pdf").status_code == 200
    assert client.get(f"/api/figures/{p_b['id']}/Fig1.png").status_code == 200

    # Admin restricts group key "Fertility" to Admin-only (allowed_user_ids=[]) -> Alice now loses access to Paper B & Fertility group
    client.post("/api/auth/logout")
    assert _login(client, "admin@papertrack.local", "papertrack-dev-admin").status_code == 200
    g_perm = client.put(
        "/api/admin/permissions",
        json={
            "scope_type": "group_key",
            "scope_value": g_fert,
            "display_label": "Fertility",
            "is_restricted": True,
            "allowed_user_ids": [],
        },
    )
    assert g_perm.status_code == 200
    # Admin still sees both papers
    assert len(client.get("/api/papers").json()["papers"]) == 2

    client.post("/api/auth/logout")
    assert _login(client, "alice2@lab.edu", "strongpassword123").status_code == 200
    assert [p["id"] for p in client.get("/api/papers").json()["papers"]] == [p_a["id"]]
    assert client.get(f"/api/papers/{p_b['id']}/pdf").status_code == 403
    assert all(g["id"] != g_fert for g in client.get("/api/groups").json()["groups"])


def test_real_pypdfium2_in_memory_figure_extraction():
    import os

    sample_env = os.getenv("SAMPLE_TEST_PDF", "").strip()
    if not sample_env:
        pytest.skip("Set SAMPLE_TEST_PDF=/path/to/paper.pdf to run real PDF extraction test")
    sample_pdf = Path(sample_env)
    if not sample_pdf.exists():
        pytest.skip("Sample local PDF not present")
    figs = [{"id": "Figure 1", "page_number": 1}]
    out = extract_figure_pages_png(sample_pdf.read_bytes(), figs, scale=1.5)
    assert "Figure_1_p1.png" in out
    assert out["Figure_1_p1.png"][:8] == b"\x89PNG\r\n\x1a\n"
    assert len(out["Figure_1_p1.png"]) > 10_000
