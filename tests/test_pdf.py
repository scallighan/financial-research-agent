from io import BytesIO

from pypdf import PdfReader
from pypdf.generic import DictionaryObject

from financial_research.models import Plan, ResearchRequest, Run, StepResult
from financial_research.pdf import build_report_pdf


def report_run(text: str) -> Run:
    return Run(
        owner="owner",
        request=ResearchRequest(
            objective="Compare GME, AMC, and KOSS with cited evidence.", tickers=["GME", "AMC", "KOSS"]
        ),
        plan=Plan.model_validate(
            {
                "title": "GME / AMC / KOSS research",
                "steps": [
                    {"id": "public", "title": "Evidence", "kind": "company", "instruction": "Research"},
                    {
                        "id": "report",
                        "title": "Report",
                        "kind": "report",
                        "instruction": "Synthesize",
                        "depends_on": ["public"],
                    },
                ],
            }
        ),
        status="completed",
        results={"report": StepResult(status="completed", text=text)},
    )


def test_pdf_preserves_searchable_financial_text_tables_and_clickable_citations():
    source = "https://www.sec.gov/Archives/filing.htm?company=GME&year=2026"
    text = f"""# Executive summary

**Reported liquidity** and *conditional scenarios*: Δ cash €10 — not a prediction.

| Company | Evidence |
| --- | --- |
| GME | $1,234.56 and α scenario |
| AMC | See [official filing]({source}) |

1. Verify dilution.
2. Compare assumptions.
   - Preserve private provenance.

> Internal opinion is not issuer guidance.

Bare source: https://investor.gamestop.com/

~~Superseded assumption~~

```text
Cash runway = available cash / quarterly cash use
```

Unsafe text: <img src="https://invalid.example/tracker"/> [blocked](javascript:alert(1))
"""
    data = build_report_pdf(report_run(text))
    assert data.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(data))
    extracted = "\n".join(page.extract_text() for page in reader.pages)
    for expected in (
        "Original research objective",
        "Executive summary",
        "Δ cash €10",
        "$1,234.56",
        "α scenario",
        "Verify dilution",
        "Preserve private provenance",
        "Cash runway",
        "Page 1",
    ):
        assert expected in extracted
    actions = [
        annotation.get_object().get("/A", {})
        for page in reader.pages
        for annotation in page.get("/Annots", [])
    ]
    links = [action["/URI"] for action in actions]
    assert source in links
    assert "https://investor.gamestop.com/" in links
    assert all(link.startswith(("https://", "http://")) for link in links)
    assert all(action["/S"] == "/URI" for action in actions)
    root = reader.trailer["/Root"]
    assert isinstance(root, DictionaryObject)
    assert "/JavaScript" not in root


def test_pdf_paginates_long_tables_without_losing_final_rows_or_sources():
    text = "## Evidence comparison\n\n| Row | Research |\n| --- | --- |\n"
    text += "\n".join(
        f"| {index} | Evidence for company {index}; verify as-of dates. |" for index in range(120)
    )
    text += "\n\n## Sources\n\n[Final source](https://www.sec.gov/)\n\nEnd of research."
    reader = PdfReader(BytesIO(build_report_pdf(report_run(text))))
    assert len(reader.pages) > 1
    extracted = "\n".join(page.extract_text() for page in reader.pages)
    assert "Evidence for company 119" in extracted
    assert "Final source" in extracted
    assert "End of research." in extracted
