from __future__ import annotations

import pytest

from tests.synthetic import SyntheticEnv, build_env


@pytest.fixture()
def env(tmp_path) -> SyntheticEnv:
    e = build_env(tmp_path)
    try:
        yield e
    finally:
        e.client.close()
        e.db.dispose()


@pytest.fixture()
def client(env: SyntheticEnv):
    return env.client
