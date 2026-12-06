import httpx
from fastapi import HTTPException


async def request(service: str, method: str, url: str, **kwargs) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.request(method, url, **kwargs)
    except httpx.TimeoutException as error:
        raise HTTPException(504, detail={"service": service, "message": "Сервис не ответил вовремя"}) from error
    except httpx.RequestError as error:
        raise HTTPException(503, detail={"service": service, "message": "Сервис недоступен"}) from error
    if not response.is_success:
        code = response.status_code if response.status_code in (503, 504) else 502
        detail = {"service": service, "message": "Не удалось выполнить запрос к сервису"}
        if code in (503, 504):
            try:
                upstream = response.json().get("detail")
                if isinstance(upstream, dict) and {"service", "message"} <= upstream.keys():
                    detail = upstream
            except (ValueError, AttributeError):
                pass
        raise HTTPException(code, detail=detail)
    return response
