from django.shortcuts import render
from rest_framework import mixins, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.models import User
from apps.audit.services import log_access

from .access import can_edit_patient, visible_patients
from .serializers import PatientSerializer


class PatientViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """Patients are never deleted through the API: there is no DELETE route."""

    serializer_class = PatientSerializer

    def get_queryset(self):
        # Anything outside this queryset gives a 404, so existence isn't leaked.
        return visible_patients(self.request.user).order_by("full_name")

    def perform_create(self, serializer):
        if self.request.user.role != User.Role.PATIENT:
            raise PermissionDenied("Only patient accounts can add patients.")
        patient = serializer.save(account=self.request.user)
        log_access(self.request, patient, "create")

    def perform_update(self, serializer):
        if not can_edit_patient(self.request.user, serializer.instance):
            raise PermissionDenied("You cannot edit this patient.")
        patient = serializer.save()
        log_access(self.request, patient, "update")

    def retrieve(self, request, *args, **kwargs):
        patient = self.get_object()
        log_access(request, patient, "view")
        return Response(self.get_serializer(patient).data, status=status.HTTP_200_OK)
# Create your views here.
