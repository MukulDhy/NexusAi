"""Provision the demo workspace: synthetic database connection + sample documents."""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import Organization
from app.services.connections import ensure_demo_connection
from app.services.documents import DuplicateDocument, create_document

DOCS_DIR = Path(__file__).resolve().parent.parent / "demo" / "documents"

TITLES = {
    "refund_policy.md": "Refund and Returns Policy",
    "shipping_policy.md": "Shipping Policy",
    "company_overview.md": "Company Overview",
    "supplier_agreement_voltline.md": "Supplier Agreement — Voltline Components",
    "product_catalog.md": "Product Catalog 2026",
    "marketing_strategy_2026.md": "Marketing Strategy 2026",
    "business_review_h1_2026.md": "Business Performance Summary H1 2026",
}


def provision_demo(db: Session, org: Organization, user_id: uuid.UUID) -> None:
    ensure_demo_connection(db, org.id, user_id)
    for path in sorted(DOCS_DIR.glob("*.md")):
        try:
            create_document(db, org.id, user_id, path.name, "text/markdown", path.read_bytes(),
                            title=TITLES.get(path.name))
        except DuplicateDocument:
            pass
