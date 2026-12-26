from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import DEFAULT_API_TOKEN, Settings


@pytest.mark.parametrize("token", [DEFAULT_API_TOKEN, "short", ""])
def test_prod_refuses_guessable_tokens(token):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="prod", api_token=token)


def test_prod_accepts_a_long_token_and_dev_keeps_the_default():
    assert Settings(_env_file=None, env="prod", api_token="x" * 32).is_prod
    assert not Settings(_env_file=None).is_prod
