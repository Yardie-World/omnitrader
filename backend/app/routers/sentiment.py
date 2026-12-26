from typing import Annotated

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.sentiment import Sentiment
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.finbert_pipeline import get_pipeline

router = APIRouter()

# Same symbol grammar used by the execution/portfolio/LLM routes; general
# (non-instrument) sentiment uses the reserved "GENERAL" asset.
_ASSET_RE = r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,31}$"


class SentimentRequest(BaseModel):
    asset: str = Field(default="GENERAL", min_length=1, max_length=32, pattern=_ASSET_RE)
    text: str = Field(..., max_length=5000)
    source: str = Field(default="user_input", max_length=64)


class BatchSentimentRequest(BaseModel):
    asset: str = Field(default="GENERAL", min_length=1, max_length=32, pattern=_ASSET_RE)
    headlines: list[Annotated[str, StringConstraints(max_length=1000)]] = Field(default_factory=list, max_length=50)


@router.post("/analyze")
async def analyze_sentiment(req: SentimentRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Sentiment inference (FinBERT) is CPU/IO heavy; offload it so it cannot
    # stall the event loop for every other request.
    result = await asyncio.to_thread(get_pipeline().analyze_text, req.text)
    db.add(
        Sentiment(
            user_id=user.id,
            asset=req.asset.upper(),
            source=req.source,
            text=req.text[:1000],
            label=result["label"],
            score=result["score"],
            compound=result["compound"],
        )
    )
    await db.commit()
    return {"asset": req.asset.upper(), **result}


@router.post("/batch")
async def analyze_batch(req: BatchSentimentRequest, user: User = Depends(get_current_user)):
    return await asyncio.to_thread(get_pipeline().analyze_batch, req.headlines)


@router.get("/history/{asset}")
async def get_sentiment_history(asset: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    clean = (asset or "").strip().upper()
    if len(clean) > 32 or not clean or not all(ch.isalnum() or ch in "./=-" for ch in clean):
        raise HTTPException(status_code=400, detail="Invalid asset")
    result = await db.execute(
        select(Sentiment)
        .where(Sentiment.user_id == user.id, Sentiment.asset == clean)
        .order_by(Sentiment.created_at.desc())
        .limit(50)
    )
    return [
        {
            "text": (s.text or "")[:100],
            "label": s.label,
            "score": s.score,
            "compound": s.compound,
            "timestamp": s.created_at.isoformat() if s.created_at else None,
        }
        for s in result.scalars().all()
    ]
