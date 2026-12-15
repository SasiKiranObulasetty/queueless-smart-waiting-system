"""FastAPI application entrypoint for QueueLess - Smart Waiting System."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import BASE_DIR, get_settings
from backend.db import get_db, init_db
from backend.models import PriorityTier, ServiceCounter, TokenStatus
from backend.schemas import (
    AnalyticsResponse,
    CounterCreateRequest,
    CounterSummaryResponse,
    CounterUpdateRequest,
    QueueBoardResponse,
    TokenActionRequest,
    TokenBookRequest,
    TokenResponse,
)
from backend.services.analytics_service import compute_analytics
from backend.services.queue_service import (
    DomainError,
    book_token,
    call_next_token,
    cancel_token,
    complete_token,
    create_counter,
    get_queue_board,
    get_token_status,
    list_counters,
    list_tokens,
    mark_no_show,
    update_counter,
)

FRONTEND_DIR: Path = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize SQLite schema and optional seed data on startup."""
    init_db()
    yield


def create_app() -> FastAPI:
    """Create and configure the QueueLess FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=(
            "Multi-counter smart waiting queue API with priority scheduling, "
            "moving-average ETA estimation, and strict lifecycle state transitions."
        ),
        lifespan=lifespan,
    )

    @app.exception_handler(DomainError)
    async def domain_error_handler(
        _request: Request, exc: DomainError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message},
        )

    @app.get("/health", tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> dict[str, object]:
        try:
            counter_count = db.scalar(select(func.count(ServiceCounter.id))) or 0
        except Exception as exc:  # pragma: no cover - defensive DB outage check
            raise HTTPException(status_code=503, detail="Database unavailable") from exc
        return {
            "status": "ok",
            "service": "QueueLess",
            "db_connected": True,
            "counters": int(counter_count),
        }

    # --- Counters ---
    @app.get("/api/counters", response_model=list[CounterSummaryResponse], tags=["counters"])
    def api_list_counters(
        db: Session = Depends(get_db),
    ) -> list[CounterSummaryResponse]:
        return list_counters(db)

    @app.post(
        "/api/counters",
        response_model=CounterSummaryResponse,
        status_code=201,
        tags=["counters"],
    )
    def api_create_counter(
        payload: CounterCreateRequest,
        db: Session = Depends(get_db),
    ) -> CounterSummaryResponse:
        return create_counter(db, payload)

    @app.patch(
        "/api/counters/{counter_code}",
        response_model=CounterSummaryResponse,
        tags=["counters"],
    )
    def api_update_counter(
        counter_code: str,
        payload: CounterUpdateRequest,
        db: Session = Depends(get_db),
    ) -> CounterSummaryResponse:
        return update_counter(db, counter_code, payload)

    @app.post(
        "/api/counters/{counter_code}/call-next",
        response_model=TokenResponse,
        tags=["staff"],
    )
    def api_call_next(
        counter_code: str,
        payload: TokenActionRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return call_next_token(db, counter_code, payload)

    # --- Live Board & Analytics ---
    @app.get("/api/board", response_model=QueueBoardResponse, tags=["board"])
    def api_get_board(db: Session = Depends(get_db)) -> QueueBoardResponse:
        return get_queue_board(db)

    @app.get("/api/analytics", response_model=AnalyticsResponse, tags=["analytics"])
    def api_get_analytics(db: Session = Depends(get_db)) -> AnalyticsResponse:
        return compute_analytics(db)

    # --- Tokens ---
    @app.post(
        "/api/tokens",
        response_model=TokenResponse,
        status_code=201,
        tags=["tokens"],
    )
    def api_book_token(
        payload: TokenBookRequest,
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return book_token(db, payload)

    @app.get("/api/tokens", response_model=list[TokenResponse], tags=["tokens"])
    def api_list_tokens(
        counter_code: str | None = Query(default=None),
        status: TokenStatus | None = Query(default=None),
        priority_tier: PriorityTier | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        db: Session = Depends(get_db),
    ) -> list[TokenResponse]:
        return list_tokens(
            db,
            counter_code=counter_code,
            status=status,
            priority_tier=priority_tier,
            limit=limit,
        )

    @app.get(
        "/api/tokens/{token_ref}",
        response_model=TokenResponse,
        tags=["tokens"],
    )
    def api_get_token(
        token_ref: str,
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return get_token_status(db, token_ref)

    @app.post(
        "/api/tokens/{token_ref}/complete",
        response_model=TokenResponse,
        tags=["staff"],
    )
    def api_complete_token(
        token_ref: str,
        payload: TokenActionRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return complete_token(db, token_ref, payload)

    @app.post(
        "/api/tokens/{token_ref}/no-show",
        response_model=TokenResponse,
        tags=["staff"],
    )
    def api_no_show_token(
        token_ref: str,
        payload: TokenActionRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return mark_no_show(db, token_ref, payload)

    @app.post(
        "/api/tokens/{token_ref}/cancel",
        response_model=TokenResponse,
        tags=["tokens"],
    )
    def api_cancel_token(
        token_ref: str,
        payload: TokenActionRequest | None = Body(default=None),
        db: Session = Depends(get_db),
    ) -> TokenResponse:
        return cancel_token(db, token_ref, payload)

    # --- Static Frontend Routes ---
    if FRONTEND_DIR.exists():
        app.mount(
            "/static",
            StaticFiles(directory=FRONTEND_DIR.as_posix()),
            name="static",
        )

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

        @app.get("/styles.css", include_in_schema=False)
        def serve_styles() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "styles.css", media_type="text/css")

        @app.get("/app.js", include_in_schema=False)
        def serve_script() -> FileResponse:
            return FileResponse(
                FRONTEND_DIR / "app.js", media_type="application/javascript"
            )

    return app


app = create_app()
