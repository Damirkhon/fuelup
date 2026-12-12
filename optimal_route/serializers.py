from rest_framework import serializers

from .usa import is_in_usa


class LocationSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)

    def validate(self, attrs):
        # Runs after the range checks above, and before any routing call,
        # so an invalid location never spends API quota.
        if not is_in_usa(attrs['lat'], attrs['lng']):
            raise serializers.ValidationError('Location must be within the USA.')
        return attrs


class RouteRequestSerializer(serializers.Serializer):
    start_location = LocationSerializer()
    finish_location = LocationSerializer()