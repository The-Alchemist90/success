from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine
from app.core.limiter import limiter
from app.routers import activity, auth, courses, learning, lessons, mentors, mentorships, modules, network, posts, projects, users, workspace, communities, resources, library, files

app = FastAPI(
    title=settings.app_name,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,  
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Client"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(courses.router)
app.include_router(modules.router)
app.include_router(lessons.router)
app.include_router(learning.router)
app.include_router(posts.router)
app.include_router(activity.router)
app.include_router(network.connections)
app.include_router(network.chat)
app.include_router(mentors.router)
app.include_router(mentorships.router)
app.include_router(workspace.router)
app.include_router(projects.router)
app.include_router(communities.router)
app.include_router(resources.router)
app.include_router(library.router)
app.include_router(files.router)


@app.get("/health", tags=["System"])
def health():
    with engine.connect() as conn:
        tables = conn.execute(
            text(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
            )
        ).scalar_one()
    return {"status": "ok", "database": "connected", "tables": tables}