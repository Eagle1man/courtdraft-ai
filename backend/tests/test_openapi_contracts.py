from __future__ import annotations

import importlib
import sys
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings


def _import_criminal_router() -> Any:
    """Import the criminal router with real dependencies.

    Раньше здесь ставились заглушки `drafts`/`masking`, потому что
    зависимость `app.api.routes.drafts` не импортировалась (SyntaxError).
    Теперь модуль импортируется штатно, и заглушка ломала тест: в
    `sys.modules` оставался поддельный `drafts` без `get_session`.
    """
    importlib.import_module("app.api.routes.drafts")
    importlib.import_module("app.api.routes.masking")
    sys.modules.pop("app.api.routes.criminal", None)
    router = importlib.import_module("app.api.routes.criminal").router
    return router


def _build_app(*, criminal_enabled: bool = False) -> FastAPI:
    from app.api.routes import cards, cases, practice, system

    settings = Settings(_env_file=None, criminal_enabled=criminal_enabled)  # type: ignore[call-arg]
    app = FastAPI(title="CourtDraft AI", version="0.1.0")
    app.state.settings = settings
    app.include_router(system.router)
    app.include_router(cases.router)
    app.include_router(cards.router)
    app.include_router(practice.router)
    if criminal_enabled:
        app.include_router(_import_criminal_router())
    return app


def _schema(*, criminal_enabled: bool = False) -> dict[str, Any]:
    app = _build_app(criminal_enabled=criminal_enabled)
    with TestClient(app) as client:
        response = client.get("/openapi.json")
        assert response.status_code == 200
        data = response.json()
    assert isinstance(data, dict)
    return data


def _operation(schema: dict[str, Any], path: str, method: str) -> dict[str, Any]:
    paths = schema["paths"]
    assert path in paths, f"missing path {path}"
    item = paths[path]
    assert method in item, f"missing method {method} for {path}"
    op = item[method]
    assert isinstance(op, dict)
    return op


def _param(
    schema: dict[str, Any], path: str, method: str, name: str
) -> dict[str, Any]:
    op = _operation(schema, path, method)
    params = op.get("parameters", [])
    for param in params:
        if isinstance(param, dict) and param.get("name") == name:
            return param
    raise AssertionError(f"missing param {name} for {method.upper()} {path}")


def _response_schema(
    schema: dict[str, Any], path: str, method: str, status_code: str
) -> dict[str, Any]:
    op = _operation(schema, path, method)
    responses = op.get("responses", {})
    assert status_code in responses, f"missing response {status_code} for {path}"
    content = responses[status_code].get("content", {})
    json_content = content.get("application/json", {})
    ref_schema = json_content.get("schema")
    assert isinstance(ref_schema, dict), f"missing json schema for {path} {status_code}"
    return ref_schema


def _resolve_ref(schema: dict[str, Any], ref_schema: dict[str, Any]) -> dict[str, Any]:
    if "$ref" not in ref_schema:
        return ref_schema
    ref = ref_schema["$ref"]
    assert isinstance(ref, str) and ref.startswith("#/components/schemas/")
    name = ref.rsplit("/", 1)[-1]
    comps = schema.get("components", {}).get("schemas", {})
    assert name in comps, f"missing component schema {name}"
    resolved = comps[name]
    assert isinstance(resolved, dict)
    return resolved


def _component(schema: dict[str, Any], name: str) -> dict[str, Any]:
    comps = schema.get("components", {}).get("schemas", {})
    assert name in comps, f"missing component schema {name}"
    comp = comps[name]
    assert isinstance(comp, dict)
    return comp


def test_openapi_json_returns_version_and_title() -> None:
    schema = _schema()
    assert schema.get("openapi", "").startswith("3.")
    info = schema.get("info", {})
    assert info.get("title")
    assert info.get("version")


def test_required_paths_present() -> None:
    schema = _schema(criminal_enabled=True)
    paths = set(schema["paths"].keys())
    required = {
        "/api/health",
        "/api/cases",
        "/api/cases/{case_id}/documents",
        "/api/cards",
        "/api/cards/{card_id}/graph",
        "/api/practice/judge",
        "/api/criminal/cases/{case_id}/analyze",
    }
    missing = required - paths
    assert not missing, f"missing required paths: {sorted(missing)}"


def test_health_operation_has_200_response_schema() -> None:
    schema = _schema()
    op = _operation(schema, "/api/health", "get")
    assert "200" in op.get("responses", {})
    ref_schema = _response_schema(schema, "/api/health", "get", "200")
    resolved = _resolve_ref(schema, ref_schema)
    props = resolved.get("properties", {})
    for field in ("status", "version", "components"):
        assert field in props


def test_practice_judge_court_param_is_required_query() -> None:
    schema = _schema()
    court = _param(schema, "/api/practice/judge", "get", "court")
    assert court.get("in") == "query"
    assert court.get("required") is True
    court_schema = court.get("schema", {})
    assert court_schema.get("type") == "string"


def test_practice_judge_optional_params_match_actual_signature() -> None:
    schema = _schema()
    judge = _param(schema, "/api/practice/judge", "get", "judge")
    article = _param(schema, "/api/practice/judge", "get", "article")
    year_from = _param(schema, "/api/practice/judge", "get", "year_from")
    year_to = _param(schema, "/api/practice/judge", "get", "year_to")

    assert judge.get("required") is not True
    assert article.get("required") is not True
    assert year_from.get("required") is not True
    assert year_to.get("required") is not True

    assert year_from.get("schema", {}).get("anyOf") or year_from.get("schema", {}).get("type") in {"integer", "null"}
    assert year_to.get("schema", {}).get("anyOf") or year_to.get("schema", {}).get("type") in {"integer", "null"}


def test_practice_judge_response_schema_has_required_contract_fields() -> None:
    schema = _schema()
    ref_schema = _response_schema(schema, "/api/practice/judge", "get", "200")
    resolved = _resolve_ref(schema, ref_schema)
    props = set(resolved.get("properties", {}).keys())
    required = set(resolved.get("required", []))

    # Full contract fields must exist in schema.
    expected_props = {
        "court",
        "judge",
        "judge_matched",
        "article",
        "year_from",
        "year_to",
        "total",
        "outcomes",
        "outcome_reported",
        "appeal",
        "appeal_reported",
        "motivations",
        "items",
        "disclaimer",
        "empty_reason",
        "notes",
    }
    assert expected_props.issubset(props)

    # Fields without defaults must be required by schema.
    assert {"court", "judge", "judge_matched", "article", "total", "outcomes", "appeal", "disclaimer"}.issubset(required)
    assert "Unknown" not in props


def test_practice_judge_empty_call_matches_response_schema_fields() -> None:
    app = _build_app()
    with TestClient(app) as client:
        response = client.get("/api/practice/judge", params={"court": "Test court"})

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)

    schema = _schema()
    comp = _component(schema, "JudgePracticeResponse")
    required = set(comp.get("required", []))
    assert required.issubset(body.keys())

    # Empty/degraded call should still be honest and structurally complete.
    assert body["court"] == "Test court"
    assert body["judge_matched"] is False
    assert isinstance(body["total"], int)
    assert isinstance(body["outcomes"], dict)
    assert isinstance(body["appeal"], dict)
    assert isinstance(body["items"], list)
    assert isinstance(body["disclaimer"], str)
    assert body["disclaimer"]


def test_judge_practice_component_has_no_additional_properties_chaos() -> None:
    schema = _schema()
    comp = _component(schema, "JudgePracticeResponse")
    # Pydantic models should not declare open-ended additionalProperties=true.
    assert comp.get("additionalProperties") is not True


def test_card_out_schema_contains_fields_used_by_pipeline_js() -> None:
    schema = _schema()
    card_out = _component(schema, "CardOut")
    props = set(card_out.get("properties", {}).keys())
    required = set(card_out.get("required", []))

    # Fields actually used by frontend/pipeline.js.
    used = {
        "id",
        "type",
        "title",
        "status",
        "needs_check",
        "priority",
        "created",
        "data",
        "source_refs",
        "links",
    }
    assert used.issubset(props)
    assert used.issubset(required)


def test_cards_list_and_graph_responses_use_card_schemas() -> None:
    schema = _schema()
    list_200 = _response_schema(schema, "/api/cards", "get", "200")
    assert list_200.get("type") == "array"
    items = list_200.get("items", {})
    resolved_item = _resolve_ref(schema, items)
    assert resolved_item.get("title") == "CardOut" or "id" in resolved_item.get("properties", {})

    graph_200 = _response_schema(schema, "/api/cards/{card_id}/graph", "get", "200")
    resolved_graph = _resolve_ref(schema, graph_200)
    graph_props = resolved_graph.get("properties", {})
    for field in ("card", "outgoing", "incoming", "edges"):
        assert field in graph_props


def test_card_graph_component_is_structurally_typed() -> None:
    schema = _schema()
    graph = _component(schema, "CardGraphOut")
    props = graph.get("properties", {})
    assert props["outgoing"]["type"] == "array"
    assert props["incoming"]["type"] == "array"
    assert props["edges"]["type"] == "array"
    # edges are objects with string fields in runtime; schema should not be unknown blobs.
    edge_items = props["edges"].get("items", {})
    assert edge_items.get("type") == "object" or "$ref" in edge_items


def test_openapi_paths_are_unique_and_have_operations() -> None:
    schema = _schema(criminal_enabled=True)
    paths = schema.get("paths", {})
    assert paths
    assert len(paths) == len(set(paths))
    for _path, item in paths.items():
        assert isinstance(item, dict)
        assert any(m in item for m in ("get", "post", "put", "patch", "delete"))


def test_criminal_route_present_in_schema_when_contour_enabled() -> None:
    schema = _schema(criminal_enabled=True)
    op = _operation(schema, "/api/criminal/cases/{case_id}/analyze", "post")
    responses = op.get("responses", {})
    assert "200" in responses
    # Real route can return 404/409/503; schema should document them.
    for code in ("404", "409", "503"):
        assert code in responses, f"criminal analyze missing documented {code} response"


def test_criminal_disabled_returns_404_and_enabled_schema_documents_error_codes() -> None:
    # Disabled contour: router mounted but feature flag off returns 404.
    # DB dependency is overridden because this contract test checks contour
    # behavior, not DB availability (DB-unavailable case is separately 503).
    from app.api.routes import cases, drafts, system

    async def _fake_session() -> Any:
        yield object()

    settings = Settings(_env_file=None, criminal_enabled=False)  # type: ignore[call-arg]
    app = FastAPI(title="CourtDraft AI", version="0.1.0")
    app.state.settings = settings
    app.include_router(system.router)
    app.include_router(cases.router)
    app.include_router(_import_criminal_router())
    # Уголовный маршрут берёт SessionDep из drafts, поэтому переопределяем
    # именно его: иначе при недоступной БД ответ будет 503 вместо проверки флага.
    app.dependency_overrides[drafts.get_session] = _fake_session
    app.dependency_overrides[cases.get_session] = _fake_session

    with TestClient(app) as client:
        response = client.post(
            "/api/criminal/cases/00000000-0000-0000-0000-000000000001/analyze"
        )
    assert response.status_code == 404, response.text
    body = response.json()
    assert isinstance(body, dict)
    assert "detail" in body

    # Enabled contour schema documents the actual error codes.
    enabled_schema = _schema(criminal_enabled=True)
    op = _operation(enabled_schema, "/api/criminal/cases/{case_id}/analyze", "post")
    for code in ("404", "409", "503"):
        assert code in op["responses"]


def test_security_schemes_not_broken_when_absent() -> None:
    schema = _schema()
    # This project currently does not declare global OpenAPI security schemes in the
    # minimal app; contract is that schema remains valid (no dangling security refs).
    components = schema.get("components", {})
    schemes = components.get("securitySchemes", {})
    top_security = schema.get("security", [])
    assert isinstance(schemes, dict)
    assert isinstance(top_security, list)
    # If security is declared, it must reference declared schemes.
    for item in top_security:
        assert isinstance(item, dict)
        for name in item:
            assert name in schemes
