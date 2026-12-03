from django.db import connection
from django.db.utils import DatabaseError
from django.urls import path
from ninja import NinjaAPI, Status

from accounts.api import router as accounts_router
from projects.api import router

api = NinjaAPI(title="Honors Thesis Accessibility API", version="1.0.0")
api.add_router("/auth", accounts_router)
api.add_router("", router)


@api.get("/health", auth=None, response={200: dict, 503: dict})
def health(request):
    # Deploys and the container health check ask this; it answers only when the database does
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return Status(503, {"status": "database unavailable"})
    return Status(200, {"status": "ok"})


urlpatterns = [
    path("api/", api.urls),
]
