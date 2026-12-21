"""Minimal shared harness runtime (Phase 1).

The runtime is deliberately model-agnostic. It routes to an exact profile,
verifies adapter identity, executes one capability, validates provenance and
commits a transactional state update. It never calls a remote service.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from app.harnesses.adapters.base import ModelAdapter, ModelAdapterError
from app.harnesses.budgets import TokenBudget
from app.harnesses.contracts import (
    CapabilityHarness,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    HarnessTools,
    utc_now,
)
from app.harnesses.registry import HarnessProfile, HarnessRegistry
from app.harnesses.router import ModelIdentityMismatchError, ModelRouter
from app.harnesses.state import CaseRuntimeState, InMemoryStateStore, StateStore


class AdapterFactory(Protocol):
    def __call__(self, profile: HarnessProfile) -> ModelAdapter: ...


class HarnessRuntimeError(RuntimeError):
    pass


@dataclass(slots=True)
class RuntimeExecution:
    result: CapabilityResult
    state: CaseRuntimeState
    profile: HarnessProfile
    trace: dict[str, Any]


@dataclass(slots=True)
class HarnessRuntime:
    registry: HarnessRegistry
    adapter_factory: AdapterFactory
    state_store: StateStore = field(default_factory=InMemoryStateStore)
    require_provenance: bool = True
    trace_enabled: bool = True
    max_retries: int = 1
    clock: Callable[[], datetime] = utc_now
    router: ModelRouter = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.router = ModelRouter(self.registry)
        if self.max_retries < 0:
            raise HarnessRuntimeError("max_retries cannot be negative")

    async def execute(
        self,
        *,
        profile_id: str,
        capability: CapabilityHarness,
        payload: CapabilityInput,
        state: CaseRuntimeState | None = None,
        tools: HarnessTools | None = None,
        idempotency_key: str | None = None,
        budget: TokenBudget | None = None,
    ) -> RuntimeExecution:
        profile = self.router.route_by_profile(profile_id)
        description = capability.describe()
        description_errors = description.validate()
        if description_errors:
            raise HarnessRuntimeError(
                "invalid capability description: " + "; ".join(description_errors)
            )

        input_validation = capability.validate_input(payload)
        if not input_validation.ok:
            failed_result = self._failed_result(
                profile=profile,
                capability=capability,
                error="capability input validation failed",
                warnings=list(input_validation.errors),
            )
            return self._finish_without_state(
                result=failed_result, profile=profile, payload=payload,
                idempotency_key=idempotency_key or self._default_key(profile, capability, payload),
            )

        adapter = self.adapter_factory(profile)
        try:
            self.router.assert_adapter_matches(profile, adapter)
        except ModelIdentityMismatchError as exc:
            failed_result = self._failed_result(
                profile=profile,
                capability=capability,
                error=f"adapter identity mismatch: {exc}",
            )
            return self._finish_without_state(
                result=failed_result, profile=profile, payload=payload,
                idempotency_key=idempotency_key or self._default_key(profile, capability, payload),
            )

        current_state = state or self.state_store.load(payload.case_id)
        if current_state is None:
            current_state = CaseRuntimeState(case_id=payload.case_id)
        state_errors = current_state.validate()
        if state_errors:
            raise HarnessRuntimeError("invalid runtime state: " + "; ".join(state_errors))

        key = idempotency_key or self._default_key(profile, capability, payload)
        tools = tools or HarnessTools()
        started_at = self.clock()
        start_perf = time.perf_counter()
        trace_id = uuid.uuid4().hex
        attempts = 0
        last_error: ModelAdapterError | None = None

        result: CapabilityResult | None = None
        while attempts <= self.max_retries:
            attempts += 1
            try:
                result = await capability.execute(payload, current_state, adapter, tools)
                break
            except ModelAdapterError as exc:
                last_error = exc
                if not exc.retryable or attempts > self.max_retries:
                    result = self._failed_result(
                        profile=profile,
                        capability=capability,
                        error=f"model adapter error: {exc}",
                        warnings=[exc.kind.value],
                    )
                    break
            except Exception as exc:  # noqa: BLE001 - capability isolation
                result = self._failed_result(
                    profile=profile,
                    capability=capability,
                    error=f"capability crashed: {type(exc).__name__}: {exc}",
                )
                break

        if result is None:
            result = self._failed_result(
                profile=profile,
                capability=capability,
                error=f"capability produced no result ({last_error})",
            )

        self._stamp_identity(result, profile, description, trace_id, started_at)
        validation = result.validate(require_provenance=self.require_provenance)
        if not validation.ok:
            result.status = CapabilityStatus.FAILED
            result.warnings.extend(validation.errors)
            result.uncertainties.append(
                "provenance validation failed; state update was not committed"
            )

        finished_at = self.clock()
        duration_ms = round((time.perf_counter() - start_perf) * 1000, 2)
        trace = self._trace_entry(
            trace_id=trace_id,
            profile=profile,
            capability=capability,
            result=result,
            payload=payload,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            attempts=attempts,
            error=last_error.to_dict() if last_error else None,
            budget=budget.to_dict() if budget else None,
        )

        if result.status == CapabilityStatus.FAILED:
            base_version = current_state.state_version
            current_state = self._record_failure(current_state, result, trace, key)
            self.state_store.save(current_state, expected_version=base_version)
            return RuntimeExecution(
                result=result, state=current_state, profile=profile, trace=trace
            )

        patch = dict(result.state_updates)
        if self.trace_enabled:
            patch["model_execution_trace"] = list(current_state.model_execution_trace) + [trace]
        patch["capability_results"] = {
            description.capability_id: {
                "status": str(result.status),
                "trace_id": trace_id,
                "version": result.capability_version,
                "warnings": list(result.warnings),
                "uncertainties": list(result.uncertainties),
            }
        }
        apply_result = current_state.apply_patch(
            patch,
            source=f"{profile.harness_id}.{description.capability_id}",
            idempotency_key=key,
        )
        if apply_result.applied:
            self.state_store.save(apply_result.state, expected_version=current_state.state_version)
        return RuntimeExecution(
            result=result,
            state=apply_result.state,
            profile=profile,
            trace=trace,
        )

    def _finish_without_state(
        self,
        *,
        result: CapabilityResult,
        profile: HarnessProfile,
        payload: CapabilityInput,
        idempotency_key: str,
    ) -> RuntimeExecution:
        state = self.state_store.load(payload.case_id) or CaseRuntimeState(case_id=payload.case_id)
        return RuntimeExecution(result=result, state=state, profile=profile, trace={})

    @staticmethod
    def _default_key(
        profile: HarnessProfile,
        capability: CapabilityHarness,
        payload: CapabilityInput,
    ) -> str:
        raw = json.dumps(
            {
                "case_id": payload.case_id,
                "profile": profile.harness_id,
                "model": profile.model_id,
                "revision": profile.revision,
                "adapter": profile.adapter_id,
                "capability": capability.capability_id,
                "version": capability.version,
                "payload": payload.payload,
                "as_of": payload.as_of.isoformat() if payload.as_of else None,
                "options": payload.options,
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _failed_result(
        self,
        *,
        profile: HarnessProfile,
        capability: CapabilityHarness,
        error: str,
        warnings: list[str] | None = None,
    ) -> CapabilityResult:
        return CapabilityResult(
            status=CapabilityStatus.FAILED,
            data={},
            warnings=[error] + (warnings or []),
            uncertainties=["failure is not evidence; do not use as an established fact"],
            model_profile=profile.harness_id,
            harness_id=f"{profile.harness_id}.{capability.capability_id}",
            harness_version=profile.harness_version,
            capability_id=capability.capability_id,
            capability_version=capability.version,
        )

    @staticmethod
    def _stamp_identity(
        result: CapabilityResult,
        profile: HarnessProfile,
        description: Any,
        trace_id: str,
        started_at: datetime,
    ) -> None:
        if result.model_profile and result.model_profile != profile.harness_id:
            result.status = CapabilityStatus.FAILED
            result.warnings.append(
                f"result model_profile {result.model_profile!r} != routed profile "
                f"{profile.harness_id!r}"
            )
        result.model_profile = profile.harness_id
        if not result.harness_id:
            result.harness_id = f"{profile.harness_id}.{description.capability_id}"
        if not result.harness_version:
            result.harness_version = profile.harness_version
        if not result.capability_id:
            result.capability_id = description.capability_id
        if not result.capability_version:
            result.capability_version = description.version
        if not result.trace_id:
            result.trace_id = trace_id
        if result.started_at is None:
            result.started_at = started_at
        if result.finished_at is None:
            result.finished_at = utc_now()

    def _record_failure(
        self,
        state: CaseRuntimeState,
        result: CapabilityResult,
        trace: dict[str, Any],
        idempotency_key: str,
    ) -> CaseRuntimeState:
        errors = list(state.provenance_errors)
        for warning in result.warnings:
            if "provenance" in warning.lower() or "evidence" in warning.lower():
                errors.append(
                    {
                        "capability_id": result.capability_id,
                        "trace_id": result.trace_id,
                        "message": warning,
                    }
                )
        trace_list = list(state.model_execution_trace) + [trace] if self.trace_enabled else list(
            state.model_execution_trace
        )
        patch: dict[str, Any] = {"model_execution_trace": trace_list}
        if errors:
            patch["provenance_errors"] = errors
        apply_result = state.apply_patch(
            patch,
            source=f"{result.model_profile}.{result.capability_id}",
            idempotency_key=f"{idempotency_key}:failure",
        )
        return apply_result.state

    @staticmethod
    def _trace_entry(
        *,
        trace_id: str,
        profile: HarnessProfile,
        capability: CapabilityHarness,
        result: CapabilityResult,
        payload: CapabilityInput,
        started_at: datetime,
        finished_at: datetime,
        duration_ms: float,
        attempts: int,
        error: dict[str, Any] | None,
        budget: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "trace_id": trace_id,
            "capability_id": result.capability_id or capability.capability_id,
            "capability_version": result.capability_version or capability.version,
            "profile": profile.harness_id,
            "model_id": profile.model_id,
            "model_revision": profile.revision,
            "adapter_id": profile.adapter_id,
            "status": str(result.status),
            "case_id": payload.case_id,
            "as_of": payload.as_of.isoformat() if payload.as_of else None,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_ms": duration_ms,
            "attempts": attempts,
            "error": error,
            "budget": budget,
            "usage": copy.deepcopy(result.metrics.get("usage") or {}),
            "warnings": list(result.warnings),
            "uncertainties": list(result.uncertainties),
            "evidence_ref_count": len(result.evidence_refs),
        }
