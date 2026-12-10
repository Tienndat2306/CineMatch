from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class MovieRaw(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    title: str
    overview: Optional[str] = ""
    release_date: Optional[str] = None
    status: Optional[str] = None
    vote_average: Optional[float] = None
    vote_count: Optional[int] = None
    popularity: Optional[float] = None
    genres: list[dict] = Field(default_factory=list)
