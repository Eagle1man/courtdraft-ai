"""Strict model router: model_id + revision + adapter_id, never a family guess."""

from __future__ import annotations

from typing import Any

from app.harnesses.registry import HarnessProfile, HarnessRegistry, ProfileStatus


class RouterError(RuntimeError):
    pass


class ProfileNotFoundError(RouterError):
    pass


class AmbiguousProfileError(RouterError):
    pass


class ProfileNotRunnableError(RouterError):
    pass


class ModelIdentityMismatchError(RouterError):
    pass


_UNSET = object()


class ModelRouter:
    def __init__(self, registry: HarnessRegistry) -> None:
        self.registry = registry

    def route_by_profile(
        self, profile_id: str, *, require_runnable: bool = True
    ) -> HarnessProfile:
        try:
            profile = self.registry.get(profile_id)
        except Exception as exc:  # registry raises its own error type
            raise ProfileNotFoundError(f"unknown harness profile {profile_id!r}") from exc
        self._check_runnable(profile, require_runnable=require_runnable)
        return profile

    def route(
        self,
        *,
        model_id: str,
        revision: str | None = None,
        adapter_id: str | None | object = _UNSET,
        require_runnable: bool = True,
    ) -> HarnessProfile:
        """Resolve exactly one profile.

        Omitting revision is allowed only when the match is unique. Vikhr base
        and LoRA intentionally share a model_id, so a base/LoRA call without an
        adapter id is ambiguous and must fail instead of silently picking one.
        Pass adapter_id=None explicitly to select a no-adapter profile.
        """

        if not model_id or not model_id.strip():
            raise ModelIdentityMismatchError("model_id is required")

        matches = self.registry.find_exact(model_id=model_id, revision=revision)
        if adapter_id is not _UNSET:
            matches = [
                profile
                for profile in matches
                if (profile.adapter_id or None) == (adapter_id or None)
            ]
        if not matches:
            adapter_label = "any" if adapter_id is _UNSET else (adapter_id or "none")
            identity = f"{model_id}@{revision or '*'} adapter={adapter_label}"
            raise ProfileNotFoundError(f"no harness profile for {identity}")
        if len(matches) > 1:
            ids = ", ".join(profile.harness_id for profile in matches)
            raise AmbiguousProfileError(
                "ambiguous model identity; pass revision and adapter_id explicitly: " + ids
            )
        profile = matches[0]
        self._check_runnable(profile, require_runnable=require_runnable)
        return profile

    def route_from_settings(self, settings: Any) -> HarnessProfile | None:
        """Select a profile from settings.

        A disabled harness returns None. An enabled harness without an explicit
        profile is a configuration error: there is no safe default model.
        """

        if not bool(getattr(settings, "model_harness_enabled", False)):
            return None
        profile_id = str(getattr(settings, "model_harness_profile", "") or "").strip()
        if not profile_id:
            raise RouterError(
                "MODEL_HARNESS_ENABLED=true requires MODEL_HARNESS_PROFILE; "
                "no default profile is selected"
            )
        return self.route_by_profile(profile_id)

    def assert_adapter_matches(self, profile: HarnessProfile, adapter: Any) -> None:
        """Refuse an adapter whose identity differs from the profile manifest."""

        model_id = str(getattr(adapter, "model_id", "") or "")
        revision = str(getattr(adapter, "revision", "") or "")
        adapter_id = getattr(adapter, "adapter_id", None)
        if model_id != profile.model_id:
            raise ModelIdentityMismatchError(
                f"adapter model_id {model_id!r} != profile {profile.model_id!r}"
            )
        if revision != profile.revision:
            raise ModelIdentityMismatchError(
                f"adapter revision {revision!r} != profile {profile.revision!r}"
            )
        if (adapter_id or None) != (profile.adapter_id or None):
            raise ModelIdentityMismatchError(
                f"adapter_id {adapter_id!r} != profile {profile.adapter_id!r}"
            )

    @staticmethod
    def _check_runnable(profile: HarnessProfile, *, require_runnable: bool) -> None:
        if not require_runnable:
            return
        if profile.status != ProfileStatus.ACTIVE:
            raise ProfileNotRunnableError(
                f"profile {profile.harness_id!r} is {profile.status}: "
                f"{profile.blocked_reason or 'not active'}"
            )
        errors = profile.validate()
        if errors:
            raise ProfileNotRunnableError(
                f"profile {profile.harness_id!r} is invalid: " + "; ".join(errors)
            )
