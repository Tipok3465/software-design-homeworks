import os
from datetime import datetime
from typing import Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

from vyshmarket.contracts import Deposit, NewOrder, UserId

app = FastAPI(
    title="ВышМаркет",
    description="Передавай X-User-Id в каждом запросе, суммы в копейках "
    "После создания заказа оплата выполняется асинхронно.",
    openapi_tags=[
        {"name": "Счета", "description": "Счёт и баланс пользователя"},
        {"name": "Заказы", "description": "Создание и чтение заказов пользователя"},
    ],
)


class Account(BaseModel):
    user_id: str
    balance: int


class Order(BaseModel):
    id: UUID
    user_id: str
    amount: int
    description: str
    status: Literal["NEW", "FINISHED", "CANCELLED"]
    reason: Literal["ACCOUNT_NOT_FOUND", "INSUFFICIENT_FUNDS"] | None
    created_at: datetime


class ApiError(BaseModel):
    detail: str


SERVICE_ERRORS = {
    503: {"model": ApiError, "description": "Сервис недоступен"},
    504: {"model": ApiError, "description": "Сервис не ответил вовремя"},
}
NO_ACCOUNT = {404: {"model": ApiError, "description": "Счёт не найден"}}


async def forward(service: str, method: str, path: str, user_id: str, **kwargs) -> Response:
    url = os.environ[f"{service.upper()}_URL"]
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.request(
                method, url + path, headers={"X-User-Id": user_id}, **kwargs
            )
    except httpx.TimeoutException as error:
        raise HTTPException(504, f"{service}: превышено время ожидания") from error
    except httpx.RequestError as error:
        raise HTTPException(503, f"{service}: сервис недоступен") from error
    return Response(
        content=response.content, status_code=response.status_code,
        media_type=response.headers.get("content-type"),
    )


@app.post(
    "/accounts", status_code=201, tags=["Счета"], summary="Создать счёт",
    response_model=Account,
    responses={**SERVICE_ERRORS, 409: {"model": ApiError, "description": "Счёт уже существует"}},
)
async def create_account(user_id: UserId) -> Response:
    return await forward("payments", "POST", "/accounts", user_id)


@app.post(
    "/accounts/deposits", tags=["Счета"], summary="Пополнить счёт", response_model=Account,
    responses={
        **SERVICE_ERRORS, **NO_ACCOUNT,
        409: {"model": ApiError, "description": "Превышен максимальный баланс"},
    },
)
async def deposit(user_id: UserId, payload: Deposit) -> Response:
    return await forward("payments", "POST", "/accounts/deposits", user_id, json=payload.model_dump())


@app.get(
    "/accounts/balance", tags=["Счета"], summary="Посмотреть баланс", response_model=Account,
    responses={**SERVICE_ERRORS, **NO_ACCOUNT},
)
async def get_balance(user_id: UserId) -> Response:
    return await forward("payments", "GET", "/accounts/balance", user_id)


@app.post(
    "/orders", status_code=201, tags=["Заказы"], summary="Создать заказ", response_model=Order,
    description="Возвращает NEW после записи в БД. Оплата завершается в фоновом режиме.",
    responses=SERVICE_ERRORS,
)
async def create_order(user_id: UserId, payload: NewOrder) -> Response:
    return await forward("orders", "POST", "/orders", user_id, json=payload.model_dump())


@app.get(
    "/orders", tags=["Заказы"], summary="Список заказов", response_model=list[Order],
    responses=SERVICE_ERRORS,
)
async def list_orders(user_id: UserId) -> Response:
    return await forward("orders", "GET", "/orders", user_id)


@app.get(
    "/orders/{order_id}", tags=["Заказы"], summary="Статус заказа", response_model=Order,
    responses={
        **SERVICE_ERRORS,
        404: {"model": ApiError, "description": "Заказ не найден у этого пользователя"},
    },
)
async def get_order(order_id: UUID, user_id: UserId) -> Response:
    return await forward("orders", "GET", f"/orders/{order_id}", user_id)
