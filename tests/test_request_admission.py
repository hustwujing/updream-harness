import asyncio

import pytest
from fastapi import HTTPException

from sandbox_harness.common.execution.request_admission import RequestAdmission,process_share


def test_cluster_budget_is_split_exactly_without_oversubscription():
    assert [process_share(5,2,index) for index in range(2)]==[3,2]
    assert [process_share(32,3,index) for index in range(3)]==[11,11,10]
    with pytest.raises(ValueError):process_share(1,2,0)


@pytest.mark.asyncio
async def test_saturated_category_fails_fast_without_consuming_other_category():
    admission=RequestAdmission({"create":1,"control":1},wait_milliseconds=10)
    async with admission.acquire("create"):
        with pytest.raises(HTTPException) as caught:
            async with admission.acquire("create"):pass
        assert caught.value.status_code==429 and caught.value.headers=={"Retry-After":"1"}
        async with admission.acquire("control"):
            await asyncio.sleep(0)
