from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.models import User
from apps.audit.services import log_access

from .access import visible_appointments
from .models import Appointment, InvalidTransition, Service
from .serializers import (
    AppointmentCreateSerializer,
    AppointmentSerializer,
    CancelSerializer,
    ServiceSerializer,
)
from .services import BookingError, create_appointment


class ServiceViewSet(viewsets.ReadOnlyModelViewSet):
    """The services patients can book."""

    serializer_class = ServiceSerializer
    queryset = Service.objects.filter(is_active=True).order_by("name")


class AppointmentViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Book, list, view and cancel appointments. There is no edit and no delete."""

    serializer_class = AppointmentSerializer

    def get_queryset(self):
        return (
            visible_appointments(self.request.user)
            .select_related("patient", "provider__user", "service", "address")
            .order_by("-scheduled_start")
        )

    def create(self, request, *args, **kwargs):
        if request.user.role != User.Role.PATIENT:
            raise PermissionDenied("Only patient accounts can book appointments.")
        data = AppointmentCreateSerializer(data=request.data, context={"request": request})
        data.is_valid(raise_exception=True)
        try:
            appointment = create_appointment(booked_by=request.user, **data.validated_data)
        except BookingError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_access(request, appointment.patient, "create", obj=appointment)
        return Response(self.get_serializer(appointment).data, status=status.HTTP_201_CREATED)

    def retrieve(self, request, *args, **kwargs):
        appointment = self.get_object()
        log_access(request, appointment.patient, "view", obj=appointment)
        return Response(self.get_serializer(appointment).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        appointment = self.get_object()
        if appointment.booked_by_id != request.user.id:
            raise PermissionDenied("Only the person who booked can cancel.")
        data = CancelSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        if appointment.status not in (Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED):
            return Response(
                {"detail": "This appointment can no longer be cancelled."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            appointment.transition_to(
                Appointment.Status.CANCELLED, by=request.user, reason=data.validated_data["reason"]
            )
        except InvalidTransition as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_access(request, appointment.patient, "cancel", obj=appointment)
        return Response(self.get_serializer(appointment).data)