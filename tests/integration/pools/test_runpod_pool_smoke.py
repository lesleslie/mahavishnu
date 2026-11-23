"""Integration smoke test for RunPodPool.

Skipped unless BOTH ``RUNPOD_API_KEY`` and ``RUNPOD_ENDPOINT_ID`` are set
in the environment. The pool binds to a *pre-existing* RunPod serverless
endpoint, so the endpoint id is required and is not in the repository.
Run manually:
    RUNPOD_API_KEY=<key> RUNPOD_ENDPOINT_ID=<endpoint> \
        pytest tests/integration/pools/test_runpod_pool_smoke.py -v -s
"""

import os

import pytest

from mahavishnu.pools.base import PoolConfig, PoolStatus
from mahavishnu.pools.runpod_pool import RunPodPool

pytestmark = pytest.mark.skipif(
    not (os.getenv("RUNPOD_API_KEY") and os.getenv("RUNPOD_ENDPOINT_ID")),
    reason=(
        "RUNPOD_API_KEY and RUNPOD_ENDPOINT_ID not set — skipping the live "
        "RunPod smoke test"
    ),
)


@pytest.fixture
async def live_pool():
    config = PoolConfig(
        name="smoke-test-pool",
        pool_type="runpod",
        extra_config={
            "api_key": os.environ["RUNPOD_API_KEY"],
            # Required: RunPodPool binds to a pre-existing serverless
            # endpoint and refuses to construct without one. The GPU
            # type, the dependencies and the handler are configured
            # server-side in the RunPod console, so the fields below
            # are informational only — they document which endpoint
            # this smoke test expects, they do not create it.
            "endpoint_id": os.environ["RUNPOD_ENDPOINT_ID"],
            "gpu_type": "NVIDIA_GEFORCE_RTX_4090",
            "endpoint_name": "mahavishnu-smoke",
            "dependencies": [],
            "num_workers": 1,
        },
    )
    pool = RunPodPool(config=config)
    await pool.start()
    yield pool
    await pool.stop()


@pytest.mark.asyncio
async def test_live_execute_task(live_pool):
    result = await live_pool.execute_task(
        {"prompt": "hello from smoke test", "category": "general"}
    )
    assert result["status"] == "completed"
    assert result["output"] is not None
    assert live_pool._status == PoolStatus.RUNNING


@pytest.mark.asyncio
async def test_live_health_check(live_pool):
    health = await live_pool.health_check()
    assert health["status"] == "healthy"
    assert health["pool_type"] == "runpod"
