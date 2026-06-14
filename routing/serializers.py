from rest_framework import serializers


class RouteQuerySerializer(serializers.Serializer):
    """Validates the start/finish inputs for the route endpoint."""
    start = serializers.CharField(max_length=255)
    finish = serializers.CharField(max_length=255)
