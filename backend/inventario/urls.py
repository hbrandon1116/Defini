import os
from pathlib import Path

from django.http import FileResponse, HttpResponse
from django.urls import include, path, re_path
from django.views.static import serve

BASE_DIR = Path(__file__).resolve().parent.parent
standalone_frontend = BASE_DIR.parent / "frontend" / "dist" / "public"
workspace_frontend = BASE_DIR.parent / "dist" / "public"
FRONTEND_DIR = standalone_frontend if standalone_frontend.exists() else workspace_frontend
base_path = os.environ.get("INVENTARIO_BASE_PATH", "/").strip("/")
api_path = f"{base_path}/api/" if base_path else "api/"


def spa_index(request, path=""):
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(open(index_file, "rb"), content_type="text/html")
    return HttpResponse("No se encontró la interfaz compilada.", status=404)


urlpatterns = [
    path(api_path, include("api.urls")),
    re_path(
        r"^assets/(?P<path>.+)$",
        serve,
        {"document_root": str(FRONTEND_DIR / "assets")},
    ),
    re_path(
        r"^images/(?P<path>.+)$",
        serve,
        {"document_root": str(FRONTEND_DIR / "images")},
    ),
    re_path(
        r"^(?P<path>favicon\.svg|opengraph\.jpg|favicon\.ico)$",
        serve,
        {"document_root": str(FRONTEND_DIR)},
    ),
    re_path(r"^.*$", spa_index),
]
