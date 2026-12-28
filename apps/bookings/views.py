from django.shortcuts import render

# Create your views here.
from rest_framework import viewsets

from .models import Service
from .serializers import ServiceSerializer


class ServiceViewSet(viewsets.ReadOnlyModelViewSet):
    """The services patients can book."""

    serializer_class = ServiceSerializer
    queryset = Service.objects.filter(is_active=True).order_by("name")