"""Tests for event_registry -> event_identity adapter (Phase 3)."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace

from app.services import event_identity as identity_svc
from app.services import event_registry


def _mention(**overrides):
    base = {
        "event_type": "payment",
        "mention_text": "Оплата по договору",
        "quote_text": "Оплата 1000 руб.",
        "document_id": uuid.uuid4(),
        "evidence_span_id": uuid.uuid4(),
        "source_ref": "p1",
        "factual_action_date": date(2024, 5, 1),
        "amount_minor_units": 100000,
        "currency": "RUB",
        "actor_text": "ООО Ромашка",
        "counterparty_text": "ИП Иванов",
        "location_text": "Москва",
    }
    base.update(overrides)
    return event_registry.EventMentionInput(**base)


def _event(**overrides):
    base = {
        "id": uuid.uuid4(),
        "case_id": uuid.uuid4(),
        "event_type": "payment",
        "title": "ООО Ромашка ИП Иванов",
        "normalized_summary": "Оплата по договору ООО Ромашка",
        "primary_date": date(2024, 5, 1),
        "primary_date_from": None,
        "primary_date_to": None,
        "primary_amount_minor_units": 100000,
        "primary_currency": "RUB",
        "location_text": "Москва",
        "participant_ids": [],
        "attributes_json": {"actor_text": "ООО Ромашка"},
        "status": "candidate",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class TestAdapterConversion:
    def test_registry_mention_converted_without_loss(self):
        mention = _mention()
        case_id = str(uuid.uuid4())

        converted = event_registry._registry_mention_to_identity_input(mention, case_id=case_id)

        assert isinstance(converted, identity_svc.EventMentionInput)
        assert converted.event_type == mention.event_type
        assert converted.factual_action_date == mention.factual_action_date
        assert converted.document_date == mention.document_date
        assert converted.received_date == mention.received_date
        assert converted.amount_minor_units == mention.amount_minor_units
        assert converted.currency == mention.currency
        assert converted.actor_text == mention.actor_text
        assert converted.counterparty_text == mention.counterparty_text
        assert converted.location_text == mention.location_text
        assert converted.evidence_span_id == str(mention.evidence_span_id)
        assert converted.quote_text == mention.quote_text
        assert converted.case_id == case_id

    def test_provenance_preserved_when_only_doc_anchor_exists(self):
        mention = _mention(evidence_span_id=None, document_id=uuid.uuid4(), quote_text="цитата")

        converted = event_registry._registry_mention_to_identity_input(mention, case_id="c1")

        # registry treats doc+quote as provenance; adapter must not lose it
        assert converted.evidence_span_id == f"doc:{mention.document_id}"
        assert converted.quote_text == "цитата"

    def test_case_event_adapter_preserves_identity_fields(self):
        event = _event()

        converted = event_registry._case_event_to_identity_input(event)

        assert converted.event_type == "payment"
        assert converted.factual_action_date == event.primary_date
        assert converted.amount_minor_units == event.primary_amount_minor_units
        assert converted.currency == event.primary_currency
        assert converted.location_text == event.location_text
        assert converted.case_id == str(event.case_id)
        # actor context is preserved as text proxy for common module comparison
        assert "Ромашка" in (converted.actor_text or "")
        # persisted event gets stable provenance marker (not fabricated external anchor)
        assert converted.evidence_span_id == f"event:{event.id}"


class TestEvaluateIdentityViaCommonModule:
    def test_exact_match_auto_merge(self):
        case_id = uuid.uuid4()
        mention = _mention()
        event = _event(
            case_id=case_id,
            event_type=mention.event_type,
            primary_date=mention.factual_action_date,
            primary_amount_minor_units=mention.amount_minor_units,
            primary_currency=mention.currency,
            location_text=mention.location_text,
            attributes_json={
                "actor_text": mention.actor_text,
                "counterparty_text": mention.counterparty_text,
            },
        )

        result = event_registry._evaluate_identity(mention, event)

        assert result.decision == "AUTO_MERGE"
        assert result.score_total >= 90
        assert result.blockers == []
        assert result.explanation_json["adapter"] == "event_registry._evaluate_identity"
        assert result.explanation_json["case_id"] == str(case_id)

    def test_date_conflict_no_merge(self):
        case_id = uuid.uuid4()
        mention = _mention(factual_action_date=date(2024, 5, 1))
        event = _event(case_id=case_id, primary_date=date(2024, 6, 1))

        result = event_registry._evaluate_identity(mention, event)

        assert result.decision == "NO_MERGE"
        assert "conflicting_dates" in result.blockers

    def test_amount_conflict_no_merge(self):
        case_id = uuid.uuid4()
        mention = _mention(amount_minor_units=100000, currency="RUB")
        event = _event(
            case_id=case_id,
            primary_amount_minor_units=200000,
            primary_currency="RUB",
        )

        result = event_registry._evaluate_identity(mention, event)

        assert result.decision == "NO_MERGE"
        assert "conflicting_amounts" in result.blockers

    def test_missing_provenance_review(self):
        case_id = uuid.uuid4()
        mention = _mention(
            evidence_span_id=None,
            document_id=None,
            source_ref="",
            quote_text="",
        )
        # event side has synthetic provenance marker from persisted event; mention side does not
        event = _event(
            case_id=case_id,
            attributes_json={
                "actor_text": "ООО Ромашка",
                "counterparty_text": "ИП Иванов",
            },
        )

        result = event_registry._evaluate_identity(mention, event)

        assert result.decision == "REVIEW"
        assert "missing_provenance" in result.blockers

    def test_fallback_does_not_mask_conflict(self, monkeypatch):
        case_id = uuid.uuid4()
        mention = _mention(amount_minor_units=100000, currency="RUB")
        event = _event(
            case_id=case_id,
            primary_amount_minor_units=999900,
            primary_currency="RUB",
        )

        def boom(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(identity_svc, "score_event_match", boom)

        result = event_registry._evaluate_identity(mention, event)

        assert result.decision == "NO_MERGE"
        assert "AMOUNT_CONFLICT" in result.blockers
        assert result.explanation_json.get("fallback") == "builtin"
