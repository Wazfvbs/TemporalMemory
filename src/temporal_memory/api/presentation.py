"""Optional static frontend and existing read-only archive adapters, one service."""
from functools import lru_cache
from importlib.resources import files

from fastapi import HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles


def include_presentation(app, root):
    @lru_cache(maxsize=1)
    def archive():
        from temporal_memory.workbench.data import WorkbenchArchive
        return WorkbenchArchive(root)

    @lru_cache(maxsize=1)
    def review():
        from temporal_memory.review.data import ReviewRepository
        return ReviewRepository(root)

    @app.get("/api/workbench/{route}")
    def archived(route: str, id: str = ""):
        if route not in {"catalog", "scene", "graph", "review"}:
            raise HTTPException(404, detail="archive_route_not_found")
        try:
            method = getattr(archive(), route)
            return method() if route == "catalog" else method(id)
        except (ValueError, KeyError, FileNotFoundError, StopIteration):
            raise HTTPException(400, detail="archive_unavailable_or_invalid") from None

    # Match only the six old GET endpoints; they cannot intercept online routes.
    def legacy_json(route, run="", id="", scope=""):
        try:
            repo = review()
            return {"manifest": lambda: repo.manifest(), "approval": lambda: repo.approval(),
                    "overview": lambda: repo.overview(run), "scenario": lambda: repo.scenario(run, id),
                    "queries": lambda: repo.queries(run, full=scope == "dev"),
                    "calls": lambda: repo.calls(run)}[route]()
        except (ValueError, KeyError, FileNotFoundError):
            raise HTTPException(400, detail="review_unavailable_or_invalid") from None

    def endpoint(route):
        def get(run: str = "", id: str = "", scope: str = ""):
            return legacy_json(route, run, id, scope)
        return get

    for name in ("manifest", "approval", "overview", "scenario", "queries", "calls"):
        app.add_api_route("/api/" + name, endpoint(name), methods=["GET"], name="legacy_" + name)

    def asset(name, mime):
        def get():
            return Response(files("temporal_memory.review").joinpath("assets", name).read_bytes(), media_type=mime)
        return get

    for url, name, mime in (("/legacy", "index.html", "text/html"), ("/review.js", "review.js", "text/javascript"),
                            ("/approval.js", "approval.js", "text/javascript"), ("/review.css", "review.css", "text/css")):
        app.add_api_route(url, asset(name, mime), methods=["GET"], include_in_schema=False)
    dist = root / "frontend/dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
