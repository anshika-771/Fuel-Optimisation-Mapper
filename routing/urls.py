from django.urls import path

from routing.views import RouteAPIView, map_view

urlpatterns = [
    path("api/route/", RouteAPIView.as_view(), name="route-api"),
    path("map/", map_view, name="map-viewer"),
]
