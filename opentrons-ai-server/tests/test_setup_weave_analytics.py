"""Unit tests for setup_weave_analytics: WANDB_API_KEY handling.

Without a key, weave.init prompts on stdin and hangs the first request (local runs).
"""

import os
from typing import Iterator
from unittest.mock import MagicMock

import pytest
import weave
from api.domain import anthropic_predict
from api.settings import Settings
from pydantic import SecretStr


@pytest.fixture(autouse=True)
def reset_weave_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(anthropic_predict, "_weave_initialized", False)
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    yield
    # setup_weave_analytics writes os.environ directly; monkeypatch.delenv restores the prior state.
    os.environ.pop("WANDB_API_KEY", None)


def _use_wandb_key(monkeypatch: pytest.MonkeyPatch, key: str) -> MagicMock:
    settings = Settings(wandb_api_key=SecretStr(key))
    monkeypatch.setattr(anthropic_predict, "get_settings", lambda: settings)
    weave_init = MagicMock()
    monkeypatch.setattr(weave, "init", weave_init)
    return weave_init


@pytest.mark.unit
def test_weave_init_skipped_when_wandb_key_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    weave_init = _use_wandb_key(monkeypatch, "default_wandb_api_key")

    anthropic_predict.setup_weave_analytics(True)

    weave_init.assert_not_called()
    assert "WANDB_API_KEY" not in os.environ


@pytest.mark.unit
def test_weave_init_exports_wandb_key_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    weave_init = _use_wandb_key(monkeypatch, "test-key")

    anthropic_predict.setup_weave_analytics(True)

    weave_init.assert_called_once()
    assert os.environ["WANDB_API_KEY"] == "test-key"
