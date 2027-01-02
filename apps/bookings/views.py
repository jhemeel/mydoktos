from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.models import User
from apps.audit.services import log_access
from apps.payments.serializers import PaymentSerializer
from apps.payments.services import PaymentError, get_or_create_invoice, start_payment

from .access import is_assigned_provider, visible_appointments
from .models import Appointment, InvalidTransition, Service
from .serializers import (
    AppointmentCreateSerializer,
    AppointmentSerializer,
    CancelSerializer,
    ServiceSerializer,
)
from . import provider_actions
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


    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        """Start a payment for this appointment. Returns what the app needs to
        open the gateway's payment page. Safe to call again to retry."""
        appointment = self.get_object()
        if appointment.booked_by_id != request.user.id:
            raise PermissionDenied("Only the person who booked can pay.")
        try:
            payment = start_payment(get_or_create_invoice(appointment))
        except PaymentError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        data = PaymentSerializer(payment).data
        data["checkout"] = payment.gateway_payload["checkout"]
        return Response(data, status=status.HTTP_201_CREATED)

    def _provider_action(self, request, name, func):
        """Shared by the four provider actions below."""
        appointment = self.get_object()
        if not is_assigned_provider(request.user, appointment):
            raise PermissionDenied("Only the assigned doctor or nurse can do this.")
        try:
            func(appointment, by=request.user)
        except BookingError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_access(request, appointment.patient, name, obj=appointment)
        return Response(self.get_serializer(appointment).data)

    @action(detail=True, methods=["post"], url_path="en-route")
    def en_route(self, request, pk=None):
        return self._provider_action(request, "en_route", provider_actions.mark_en_route)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._provider_action(request, "start", provider_actions.start_appointment)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        return self._provider_action(request, "complete", provider_actions.complete_appointment)

    @action(detail=True, methods=["post"], url_path="no-show")
    def no_show(self, request, pk=None):
        return self._provider_action(request, "no_show", provider_actions.mark_no_show)