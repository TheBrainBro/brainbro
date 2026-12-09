"""Settings, Server, General: search inside files, for admins only."""

from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from . import file_search


class FileSearchSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()


@api_view(["GET", "PUT"])
@authentication_classes([SessionAuthentication])
@permission_classes([IsAdminUser])
def file_search_view(request):
    """
    `GET` says `{"available", "enabled", "indexed", "total"}`: whether the
    server runs the extractor, the switch, and how many uploads it can read
    are done out of all of them. `PUT {"enabled"}` turns it on or off.
    """
    if request.method == "PUT":
        payload = FileSearchSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        file_search.switch(payload.validated_data["enabled"])
    return Response(
        {
            "available": file_search.available(),
            "enabled": file_search.switched_on(),
            **file_search.progress(),
        }
    )
