import asyncio

from coordinator.sweep import JobSecondsBudget


def test_sweep_budget_reserves_retries_and_rejects_overage():
    async def scenario():
        budget = JobSecondsBudget(100)
        assert await budget.reserve(60)
        assert not await budget.reserve(60)
        assert budget.reserved == 60
        assert await budget.reserve(40)
        assert budget.reserved == 100

    asyncio.run(scenario())


def test_unlimited_sweep_budget_accepts_work():
    async def scenario():
        budget = JobSecondsBudget(None)
        assert await budget.reserve(999_999)

    asyncio.run(scenario())
