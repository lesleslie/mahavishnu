"""Tests for workers/task_router.py and core/auth.py.

- task_router: pure functions — classify prompts, route to models
- auth: JWT token lifecycle with PyJWT (real signing, no mocks needed)
"""

import re
from unittest.mock import MagicMock, patch

import pytest

from mahavishnu.core.auth import JWTAuth, TokenPayload, get_auth_from_config
from mahavishnu.core.model_routing import (
    DEFAULT_MINIMAX_ROUTING,
    TASK_PATTERNS,
    TaskCategory,
    classify_task,
    get_model_for_task,
)

# =========================================================================
# TaskCategory enum
# =========================================================================


class TestTaskCategory:
    def test_is_str_enum(self):
        assert isinstance(TaskCategory.CODE_GENERATION, str)
        assert TaskCategory.CODE_GENERATION == "code_generation"

    def test_all_values(self):
        expected = {
            "code_generation",
            "code_review",
            "debugging",
            "refactoring",
            "documentation",
            "testing",
            "reasoning",
            "creative",
            "analysis",
            "vision",
            "embedding",
            "general",
            "swarm",
            "quick",
            "ml_inference",
            "agent_loop",
        }
        assert set(TaskCategory) == expected

    def test_task_patterns_cover_all_categories(self):
        # GENERAL is the fallback, not in TASK_PATTERNS
        for cat in TaskCategory:
            if cat != TaskCategory.GENERAL:
                assert cat in TASK_PATTERNS
        assert TaskCategory.GENERAL not in TASK_PATTERNS


# =========================================================================
# classify_task
# =========================================================================


class TestClassifyTask:
    def test_empty_prompt(self):
        assert classify_task("") == TaskCategory.GENERAL

    def test_none_prompt(self):
        # None is coerced to string internally, falls through to GENERAL
        assert classify_task(None) == TaskCategory.GENERAL

    def test_code_generation(self):
        assert (
            classify_task("Write a function to parse JSON")
            == TaskCategory.CODE_GENERATION
        )

    def test_code_generation_create(self):
        assert (
            classify_task("Create a new API endpoint for users")
            == TaskCategory.CODE_GENERATION
        )

    def test_code_generation_build(self):
        assert (
            classify_task("Build a class for database connections")
            == TaskCategory.CODE_GENERATION
        )

    def test_code_generation_script(self):
        assert (
            classify_task("Write a script to automate deployment")
            == TaskCategory.CODE_GENERATION
        )

    def test_code_review(self):
        # "code review" must appear as a phrase to beat CODE_GENERATION
        assert (
            classify_task("code review the implementation") == TaskCategory.CODE_REVIEW
        )

    def test_code_review_pr(self):
        assert (
            classify_task("Check this pull request for issues")
            == TaskCategory.CODE_REVIEW
        )

    def test_debugging(self):
        assert (
            classify_task("Fix the bug in the authentication module")
            == TaskCategory.DEBUGGING
        )

    def test_debugging_error(self):
        assert (
            classify_task("The error says NoneType has no attribute 'foo'")
            == TaskCategory.DEBUGGING
        )

    def test_debugging_traceback(self):
        assert (
            classify_task("Here's the traceback from the crash")
            == TaskCategory.DEBUGGING
        )

    def test_debugging_failing(self):
        assert classify_task("The tests are failing") == TaskCategory.DEBUGGING

    def test_refactoring(self):
        assert (
            classify_task("Refactor the user service to use dependency injection")
            == TaskCategory.REFACTORING
        )

    def test_refactoring_simplify(self):
        # "Simplify" alone might not score high enough vs other categories
        assert (
            classify_task("Refactor and simplify the payment module")
            == TaskCategory.REFACTORING
        )

    def test_documentation(self):
        # Need a prompt that scores documentation higher than code_generation
        # "document" scores 1 for docs, "comment" scores 1 for docs = 2
        assert (
            classify_task("Document and comment the API endpoints")
            == TaskCategory.DOCUMENTATION
        )

    def test_documentation_readme(self):
        assert (
            classify_task("Update the README with installation instructions")
            == TaskCategory.DOCUMENTATION
        )

    def test_testing(self):
        # Use pytest to uniquely identify testing without triggering code_generation
        assert (
            classify_task("Run pytest and add mocks for coverage")
            == TaskCategory.TESTING
        )

    def test_testing_coverage(self):
        assert (
            classify_task("Increase test coverage for auth module")
            == TaskCategory.TESTING
        )

    def test_testing_pytest(self):
        assert (
            classify_task("Add pytest fixtures for database tests")
            == TaskCategory.TESTING
        )

    def test_reasoning(self):
        assert (
            classify_task("Compare the trade-offs between REST and GraphQL")
            == TaskCategory.REASONING
        )

    def test_creative(self):
        assert (
            classify_task("Brainstorm ideas for the new dashboard design")
            == TaskCategory.CREATIVE
        )

    def test_analysis(self):
        assert (
            classify_task("Analyze the performance metrics from last month")
            == TaskCategory.ANALYSIS
        )

    def test_vision_context(self):
        assert (
            classify_task("describe this", context={"has_image": True})
            == TaskCategory.VISION
        )

    def test_vision_file_type(self):
        assert (
            classify_task("what is this", context={"file_type": "image/png"})
            == TaskCategory.VISION
        )

    def test_embedding_context(self):
        assert (
            classify_task("process this", context={"embedding": True})
            == TaskCategory.EMBEDDING
        )

    def test_vector_context(self):
        assert (
            classify_task("handle this data", context={"vector": True})
            == TaskCategory.EMBEDDING
        )

    def test_swarm(self):
        assert (
            classify_task("Run batch processing across multiple workers")
            == TaskCategory.SWARM
        )

    def test_quick(self):
        # "Quick" alone might score on other categories too — "quick summary" is unique
        assert classify_task("Quick summary of the changes") == TaskCategory.QUICK

    def test_general_fallback(self):
        assert classify_task("hello world") == TaskCategory.GENERAL

    def test_case_insensitive(self):
        assert classify_task("WRITE A FUNCTION") == TaskCategory.CODE_GENERATION

    def test_context_none(self):
        assert classify_task("write code", context=None) == TaskCategory.CODE_GENERATION


# =========================================================================
# get_model_for_task
# =========================================================================


class TestGetModelForTask:
    def test_minimax_reasoning(self):
        model, category = get_model_for_task(
            "Compare REST vs GraphQL",
            DEFAULT_MINIMAX_ROUTING,
            "DeepSeek-Flash",
        )
        assert category == TaskCategory.REASONING
        assert model == DEFAULT_MINIMAX_ROUTING[TaskCategory.REASONING]

    def test_default_model_fallback(self):
        custom_routing: dict[TaskCategory, str] = {}
        model, category = get_model_for_task(
            "unknown prompt",
            custom_routing,
            "fallback-model",
        )
        assert model == "fallback-model"

    def test_minimax_vision(self):
        model, category = get_model_for_task(
            "describe image",
            DEFAULT_MINIMAX_ROUTING,
            "DeepSeek-Flash",
            context={"has_image": True},
        )
        assert category == TaskCategory.VISION
        assert model == DEFAULT_MINIMAX_ROUTING[TaskCategory.VISION]

    def test_returns_tuple(self):
        result = get_model_for_task("test this", DEFAULT_MINIMAX_ROUTING, "default")
        assert isinstance(result, tuple)
        assert len(result) == 2


# =========================================================================
# TASK_PATTERNS completeness
# =========================================================================


class TestTaskPatterns:
    def test_all_patterns_are_valid_regex(self):
        for _category, patterns in TASK_PATTERNS.items():
            for pattern in patterns:
                # Should not raise
                re.compile(pattern)

    def test_patterns_non_empty(self):
        for category, patterns in TASK_PATTERNS.items():
            assert len(patterns) > 0, f"{category} has no patterns"

    def test_default_routing_covers_all_categories(self):
        for cat in TaskCategory:
            assert cat in DEFAULT_MINIMAX_ROUTING, f"Missing minimax routing for {cat}"


# =========================================================================
# JWTAuth
# =========================================================================


SECRET = "a" * 32  # minimum length


class TestJWTAuth:
    def test_secret_too_short(self):
        with pytest.raises(ValueError, match="32 characters"):
            JWTAuth(secret="short")

    def test_create_token(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="user-1")
        assert isinstance(token, str)
        assert len(token) > 0

    def test_create_token_with_scopes(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="user-1", scopes=["admin"])
        payload = auth.verify_token(token)
        assert payload["scopes"] == ["admin"]

    def test_create_token_default_scopes(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="user-1")
        payload = auth.verify_token(token)
        assert payload["scopes"] == ["read", "execute"]

    def test_verify_token(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="user-42")
        payload = auth.verify_token(token)
        assert payload["sub"] == "user-42"
        assert payload["user_id"] == "user-42"

    def test_verify_token_returns_token_payload(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="u1")
        payload = auth.verify_token(token)
        assert isinstance(payload, TokenPayload)

    def test_token_payload_attribute_access(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="u1", scopes=["admin"])
        payload = auth.verify_token(token)
        assert payload.user_id == "u1"
        assert payload.sub == "u1"
        assert payload.scopes == ["admin"]

    def test_token_payload_missing_attribute_raises(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="u1")
        payload = auth.verify_token(token)
        with pytest.raises(AttributeError):
            _ = payload.nonexistent_key

    def test_verify_token_default_username(self):
        """Username is set from user_id if not in token."""
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="alice")
        payload = auth.verify_token(token)
        assert payload.get("username") == "alice"

    def test_invalid_signature(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="u1")
        bad_auth = JWTAuth(secret="b" * 32)
        from mahavishnu.core.errors import AuthenticationError

        with pytest.raises(AuthenticationError, match="signature"):
            bad_auth.verify_token(token)

    def test_expired_token(self):
        auth = JWTAuth(secret=SECRET, expire_minutes=-1)
        token = auth.create_token(user_id="u1")
        from mahavishnu.core.errors import AuthenticationError

        with pytest.raises(AuthenticationError, match="expired"):
            auth.verify_token(token)

    def test_malformed_token(self):
        auth = JWTAuth(secret=SECRET)
        from mahavishnu.core.errors import AuthenticationError

        with pytest.raises(AuthenticationError, match="decode"):
            auth.verify_token("not-a-jwt")

    def test_create_access_token_basic(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_access_token(claims={"sub": "u1"})
        payload = auth.verify_token(token)
        assert payload["sub"] == "u1"

    def test_create_access_token_with_user_id(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_access_token(claims={"user_id": "u2"})
        payload = auth.verify_token(token)
        assert payload["user_id"] == "u2"

    def test_create_access_token_no_subject_raises(self):
        auth = JWTAuth(secret=SECRET)
        with pytest.raises(ValueError, match="sub.*user_id"):
            auth.create_access_token(claims={"role": "admin"})

    def test_create_access_token_extra_claims(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_access_token(
            claims={"sub": "u1"},
            extra_claims={"department": "engineering"},
        )
        payload = auth.verify_token(token)
        # Known behavior: extra_claims gets nested as a single key in the JWT
        assert payload.get("extra_claims", {}).get("department") == "engineering"

    def test_create_access_token_preserves_scopes(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_access_token(
            claims={"sub": "u1", "scopes": ["admin"]},
        )
        payload = auth.verify_token(token)
        assert payload["scopes"] == ["admin"]

    def test_create_token_extra_claims(self):
        auth = JWTAuth(secret=SECRET)
        token = auth.create_token(user_id="u1", team="backend")
        payload = auth.verify_token(token)
        assert payload["team"] == "backend"

    def test_custom_algorithm(self):
        # SHA-384 digests to 48 bytes, so RFC 7518 sets the minimum HMAC
        # key length for it at 48 bytes. SECRET is 32 bytes, which is the
        # floor for SHA-256 but below the floor for SHA-384.
        auth = JWTAuth(secret="b" * 48, algorithm="HS384")
        token = auth.create_token(user_id="u1")
        payload = auth.verify_token(token)
        assert payload["sub"] == "u1"

    def test_different_secrets_isolate(self):
        auth_a = JWTAuth(secret="a" * 32)
        auth_b = JWTAuth(secret="b" * 32)
        token_a = auth_a.create_token(user_id="shared-user")
        from mahavishnu.core.errors import AuthenticationError

        with pytest.raises(AuthenticationError):
            auth_b.verify_token(token_a)


# =========================================================================
# get_auth_from_config
# =========================================================================


class TestGetAuthFromConfig:
    def test_auth_disabled(self):
        config = MagicMock()
        config.auth = None
        assert get_auth_from_config(config) is None

    def test_auth_enabled_false(self):
        config = MagicMock()
        config.auth.enabled = False
        assert get_auth_from_config(config) is None

    def test_auth_enabled(self):
        config = MagicMock()
        config.auth.enabled = True
        with patch(
            "mahavishnu.core.auth.MultiAuthHandler", return_value=MagicMock()
        ) as mock_handler:
            handler = get_auth_from_config(config)
            assert handler is not None
            mock_handler.assert_called_once_with(config)

    def test_no_auth_attribute(self):
        config = MagicMock(spec=[])  # no .auth attribute
        assert get_auth_from_config(config) is None


# =========================================================================
# RateLimiter (task_router sliding-window implementation)
# =========================================================================


class TestRateLimiter:
    """Tests for RateLimitConfig + RateLimiter in workers/task_router.py."""

    @pytest.mark.asyncio
    async def test_allows_requests_under_limit(self) -> None:
        from mahavishnu.core.model_routing import RateLimitConfig, RateLimiter

        limiter = RateLimiter(RateLimitConfig(limit=3, window_seconds=60.0))
        for _ in range(3):
            assert await limiter.check_and_record("glm-4.7") is True

    @pytest.mark.asyncio
    async def test_blocks_burst_exceeding_limit(self) -> None:
        from mahavishnu.core.model_routing import RateLimitConfig, RateLimiter

        limiter = RateLimiter(RateLimitConfig(limit=2, window_seconds=60.0))
        assert await limiter.check_and_record("glm-4.7") is True
        assert await limiter.check_and_record("glm-4.7") is True
        assert await limiter.check_and_record("glm-4.7") is False

    @pytest.mark.asyncio
    async def test_window_expiry_resets_counter(self) -> None:
        import time as _time
        from unittest.mock import patch

        from mahavishnu.core.model_routing import RateLimitConfig, RateLimiter

        limiter = RateLimiter(RateLimitConfig(limit=1, window_seconds=1.0))
        assert await limiter.check_and_record("glm-4.7") is True
        assert await limiter.check_and_record("glm-4.7") is False

        # Simulate window expiry by advancing monotonic clock
        future = _time.monotonic() + 2.0
        with patch("mahavishnu.core.model_routing.time.monotonic", return_value=future):
            assert await limiter.check_and_record("glm-4.7") is True

    @pytest.mark.asyncio
    async def test_different_users_are_isolated(self) -> None:
        from mahavishnu.core.model_routing import RateLimitConfig, RateLimiter

        limiter = RateLimiter(RateLimitConfig(limit=1, window_seconds=60.0))
        assert await limiter.check_and_record("glm-4.7", "alice") is True
        assert await limiter.check_and_record("glm-4.7", "alice") is False
        # Bob has his own window — should be allowed
        assert await limiter.check_and_record("glm-4.7", "bob") is True

    @pytest.mark.asyncio
    async def test_different_models_are_isolated(self) -> None:
        from mahavishnu.core.model_routing import RateLimitConfig, RateLimiter

        limiter = RateLimiter(RateLimitConfig(limit=1, window_seconds=60.0))
        assert await limiter.check_and_record("glm-4.7") is True
        assert await limiter.check_and_record("glm-4.7") is False
        # Different model has its own window
        assert await limiter.check_and_record("glm-5.1") is True

    @pytest.mark.asyncio
    async def test_module_level_configure_and_get(self) -> None:
        from mahavishnu.core.model_routing import (
            RateLimitConfig,
            configure_rate_limiter,
            get_rate_limiter,
        )

        configure_rate_limiter(RateLimitConfig(limit=10, window_seconds=60.0))
        limiter = get_rate_limiter()
        assert limiter is not None
        assert await limiter.check_and_record("glm-4.7") is True
