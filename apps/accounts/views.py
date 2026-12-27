from django.shortcuts import render

# Create your views here.
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from . import otp
from .serializers import OTPRequestSerializer, OTPVerifySerializer, UserSerializer


class OTPRequestThrottle(AnonRateThrottle):
    scope = "otp_request_ip"


class OTPVerifyThrottle(AnonRateThrottle):
    scope = "otp_verify_ip"


def client_ip(request):
    # REMOTE_ADDR only. Behind a proxy, configure it so this is the real client
    # address; never trust a raw X-Forwarded-For header from the internet.
    return request.META.get("REMOTE_ADDR")


class OTPRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [OTPRequestThrottle]

    def post(self, request):
        ser = OTPRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            otp.request_otp(ser.validated_data["phone"], ip=client_ip(request))
        except otp.OTPThrottled as exc:
            return Response(
                {"detail": "Please wait before requesting another code."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(exc.retry_after)},
            )
        return Response({"detail": "A code has been sent."}, status=status.HTTP_202_ACCEPTED)


class OTPVerifyView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [OTPVerifyThrottle]

    def post(self, request):
        ser = OTPVerifySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            user = otp.verify_otp(ser.validated_data["phone"], ser.validated_data["code"])
        except otp.OTPInvalid:
            return Response({"detail": "Invalid or expired code."}, status=status.HTTP_400_BAD_REQUEST)
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
            }
        )


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)

    def patch(self, request):
        ser = UserSerializer(request.user, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)