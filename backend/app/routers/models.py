"""Model registry API."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.user import User
from app.routers.auth import get_current_superuser, get_current_user
from app.services.model_registry import list_models, load_model, train_and_register_async
from app.utils.security import mask_secret

router = APIRouter()


class TrainRequest(BaseModel):
    symbol: str = "BTC/USDT"
    horizon: int = Field(5, ge=1, le=30)
    n_splits: int = Field(6, ge=2, le=12)


@router.get("")
async def models(user: User = Depends(get_current_user)):
    return list_models()


@router.get("/{name}")
async def model_detail(name: str, user: User = Depends(get_current_user)):
    data = load_model(name)
    if not data:
        raise HTTPException(404, "Model not found")
    return data


@router.post("/train")
async def train(req: TrainRequest, user: User = Depends(get_current_superuser)):
    try:
        return await train_and_register_async(req.symbol, horizon=req.horizon, n_splits=req.n_splits)
    except Exception as exc:
        # Provider errors can embed URLs/keys; never echo them to the client.
        raise HTTPException(400, f"Training failed: {mask_secret(str(exc))[:200]}")
