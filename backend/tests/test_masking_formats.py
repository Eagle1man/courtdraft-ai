from __future__ import annotations

from app.masking.documents import mask_document_bytes


def test_json_keys_and_paths_are_not_raw_pii() -> None:
    payload = '{"Смирнова Ольга Викторовна": "+7 999 123-45-67"}'.encode()
    result = mask_document_bytes("data.json", payload, secret="test-secret")
    assert "Смирнова" not in result.masked_text
    assert "Викторовна" not in result.masked_text
    assert all("Смирнова" not in str(item.location) for item in result.findings)


def test_html_attributes_are_masked() -> None:
    payload = (
        '<p title="Смирнова Ольга Викторовна">'
        "Тел. +7 999 123-45-67</p>"
    ).encode()
    result = mask_document_bytes("page.html", payload, secret="test-secret")
    assert "Смирнова" not in result.masked_text
    assert "+7 999 123-45-67" not in result.masked_text
